"""Aplicação ASGI do JARVIS Core: API REST, WebSockets e o painel Device Center."""
from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import mimetypes
import time
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Callable

from starlette.applications import Starlette
from starlette.datastructures import MutableHeaders
from starlette.middleware import Middleware
from starlette.requests import Request
from starlette.responses import FileResponse, JSONResponse, Response
from starlette.routing import Mount, Route, WebSocketRoute
from starlette.staticfiles import StaticFiles
from starlette.websockets import WebSocket, WebSocketDisconnect

from jarvis_ai import OpenJarvisClient
from jarvis_protocol.qr import to_svg
from jarvis_security import tokens_equal

from . import __version__
from .center import CommandError, DeviceCenter, PairingError
from .config import Settings
from .db import Database
from .hub import Hub
from .interpreter import Interpreter
from .remote import Remote
from .skills import SkillError
from .tts import TtsError, WindowsTts

MAX_BODY = 16_384
MAX_WS_MESSAGE = 65_536
# O Windows às vezes registra .js como text/plain; com "nosniff" o navegador recusaria os módulos da interface.
mimetypes.add_type("text/javascript", ".js")
mimetypes.add_type("text/css", ".css")
mimetypes.add_type("application/manifest+json", ".webmanifest")
mimetypes.add_type("image/svg+xml", ".svg")

CSP = ("default-src 'self'; connect-src 'self' ws: wss:; img-src 'self' data:; media-src 'self' blob:; style-src 'self'; "
       "script-src 'self'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'")


class ApiError(Exception):
    def __init__(self, status: int, message: str, headers: dict | None = None):
        self.status, self.message, self.headers = status, message, headers or {}


class SecurityHeaders:
    """Middleware ASGI puro que acrescenta cabeçalhos de segurança às respostas HTTP."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        async def wrapped(message):
            if message["type"] == "http.response.start":
                headers = MutableHeaders(scope=message)
                headers["Content-Security-Policy"] = CSP
                headers["X-Content-Type-Options"] = "nosniff"
                headers["X-Frame-Options"] = "DENY"
                headers["Referrer-Policy"] = "no-referrer"
                if scope["path"].startswith("/api/"):
                    headers["Cache-Control"] = "no-store"
            await send(message)

        await self.app(scope, receive, wrapped)


def _setup_logging(settings: Settings) -> None:
    logger = logging.getLogger("jarvis")
    if any(isinstance(h, RotatingFileHandler) for h in logger.handlers):
        return
    logger.setLevel(logging.INFO)
    handler = RotatingFileHandler(settings.log_dir / "jarvis.log", maxBytes=1_000_000, backupCount=3,
                                  encoding="utf-8")
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s %(message)s"))
    logger.addHandler(handler)


def create_app(settings: Settings, clock: Callable[[], float] = time.time,
               ai_client: OpenJarvisClient | None = None, remote: Remote | None = None,
               voice_control: Callable[[bool], dict] | None = None,
               voice_enroll: Callable[[], dict] | None = None, tts: WindowsTts | None = None,
               voice_mics: Callable[[], list] | None = None) -> Starlette:
    remote = remote or Remote(settings.port, settings.public_url)
    tts = tts if tts is not None else WindowsTts()
    if ai_client is None and settings.ai_enabled:
        ai_client = OpenJarvisClient(settings.ai_url, settings.ai_model, settings.ai_key, settings.ai_timeout)
    _setup_logging(settings)
    db = Database(settings.db_path)
    hub = Hub(clock)
    center = DeviceCenter(settings, db, hub, Interpreter(ai_client), clock)
    center.tts_available = tts.available
    pair_failures: dict[str, list[float]] = {}
    tts_calls: dict[str, list[float]] = {}

    # ------------------------------------------------------------------ helpers
    def require_admin(request: Request) -> None:
        scheme, _, token = request.headers.get("authorization", "").partition(" ")
        if scheme.lower() != "bearer" or not tokens_equal(token.strip(), settings.admin_token):
            raise ApiError(401, "Token de administrador ausente ou inválido.", {"WWW-Authenticate": "Bearer"})

    async def read_json(request: Request) -> dict:
        size, chunks = 0, []
        async for chunk in request.stream():
            size += len(chunk)
            if size > MAX_BODY:
                raise ApiError(413, "Corpo da requisição grande demais.")
            chunks.append(chunk)
        try:
            data = json.loads(b"".join(chunks) or b"{}")
        except (ValueError, UnicodeDecodeError):
            raise ApiError(400, "JSON inválido.")
        if not isinstance(data, dict):
            raise ApiError(400, "O corpo deve ser um objeto JSON.")
        return data

    async def api_error_handler(request: Request, exc: ApiError):
        return JSONResponse({"error": exc.message}, status_code=exc.status, headers=exc.headers)

    # ------------------------------------------------------------------- HTTP
    async def index(request: Request):
        return FileResponse(settings.panel_dir / "index.html")

    async def health(request: Request):
        return JSONResponse({"status": "ok", "version": __version__, "panic": center.panic})

    async def pair(request: Request):
        ip = request.client.host if request.client else "?"
        now = clock()
        recent = [t for t in pair_failures.get(ip, []) if now - t < settings.pair_window]
        pair_failures[ip] = recent
        if len(recent) >= settings.pair_max_failures:
            raise ApiError(429, "Muitas tentativas de pareamento. Aguarde alguns minutos.",
                           {"Retry-After": str(int(settings.pair_window))})
        body = await read_json(request)
        try:
            result = center.pair(body.get("code", ""), body.get("name", ""), body.get("kind", ""),
                                 body.get("capabilities"), body.get("aliases"))
        except PairingError as exc:
            pair_failures[ip].append(now)
            center.log("security", f"Falha de pareamento de {ip}: {exc}", level="warning")
            raise ApiError(400, str(exc))
        pair_failures.pop(ip, None)
        await center.broadcast()
        return JSONResponse(result, status_code=201)

    async def state(request: Request):
        require_admin(request)
        return JSONResponse(center.state())

    async def create_command(request: Request):
        require_admin(request)
        body = await read_json(request)
        target = body.get("target") if isinstance(body.get("target"), str) else None
        try:
            cmd = await center.submit(body.get("text", ""), target=target)
        except ValueError as exc:
            raise ApiError(400, str(exc))
        return JSONResponse(cmd, status_code=201)

    async def confirm_command(request: Request):
        require_admin(request)
        body = await read_json(request)
        return await _command_op(center.confirm(request.path_params["cid"], bool(body.get("approve", False))))

    async def cancel_command(request: Request):
        require_admin(request)
        return await _command_op(center.cancel(request.path_params["cid"]))

    async def _command_op(coro):
        try:
            return JSONResponse(await coro)
        except KeyError:
            raise ApiError(404, "Comando não encontrado.")
        except CommandError as exc:
            raise ApiError(409, str(exc))

    async def create_pairing(request: Request):
        require_admin(request)
        data = center.create_pairing()
        base = str(request.base_url).rstrip("/")
        data["payload"] = json.dumps({"v": 1, "url": base, "code": data["code"]})
        status = await asyncio.to_thread(remote.status)
        link = remote.pairing_link(data["code"])
        data["link"] = link
        data["qr_svg"] = to_svg(link) if link else None
        data["remote"] = status.as_dict()
        return JSONResponse(data, status_code=201)

    async def remote_status(request: Request):
        require_admin(request)
        return JSONResponse((await asyncio.to_thread(remote.status)).as_dict())

    async def remote_enable(request: Request):
        require_admin(request)
        st = await asyncio.to_thread(remote.enable)
        center.log("security", "Acesso remoto: " + st.message, level="info" if st.serving else "warning")
        return JSONResponse(st.as_dict())

    async def voice_event(request: Request):
        """A voz do PC (Python) avisa a interface: ouvindo, trecho parcial, comando, erro."""
        require_admin(request)
        body = await read_json(request)
        kind, text = str(body.get("kind", ""))[:20], str(body.get("text", ""))[:300]
        await hub.broadcast_panels({"type": "voice", "kind": kind, "text": text})
        return JSONResponse({"ok": True})

    async def voice_mic(request: Request):
        """Liga/desliga o microfone do PC (só existe quando o Core roda dentro do programa Sexta-Feira)."""
        require_admin(request)
        body = await read_json(request)
        if voice_control is None:
            raise ApiError(501, "A voz do PC só funciona no programa Sexta-Feira (não no navegador).")
        return JSONResponse(await asyncio.to_thread(voice_control, bool(body.get("on"))))

    # ------------------------------------------------ rotas do app do celular (token do aparelho)
    # O serviço de voz do Android roda sem a página aberta; por isso fala com o Core por HTTP.
    def require_device(request: Request) -> dict:
        scheme, _, token = request.headers.get("authorization", "").partition(" ")
        dev = center.authenticate(token.strip()) if scheme.lower() == "bearer" else None
        if dev is None:
            raise ApiError(401, "Token do aparelho ausente ou inválido.", {"WWW-Authenticate": "Bearer"})
        return dev

    async def device_request(request: Request):
        dev = require_device(request)
        body = await read_json(request)
        return JSONResponse(await center._device_request(dev, {"type": "request", **body}))

    async def device_command(request: Request):
        dev = require_device(request)
        cmd = center.device_command(dev, request.path_params["cid"])
        if cmd is None:
            raise ApiError(404, "Comando não encontrado.")
        return JSONResponse(cmd)

    async def device_wake(request: Request):
        dev = require_device(request)
        try:
            return JSONResponse(center.wake_config(dev))
        except ValueError as exc:
            raise ApiError(400, str(exc))

    async def device_relay(request: Request):
        dev = require_device(request)
        if request.method == "DELETE":
            return JSONResponse({"ok": center.unregister_relay(dev)})
        body = await read_json(request)
        try:
            return JSONResponse(center.register_relay(dev, body.get("address"), body.get("port")))
        except ValueError as exc:
            raise ApiError(400, str(exc))

    # ---------------------------------------- ajustes compartilhados e voz (painel do PC ou celular)
    def require_any(request: Request) -> tuple[str, str, dict | None]:
        """Chave do painel OU token de um aparelho. Devolve (chave da voz, nome, aparelho)."""
        scheme, _, token = request.headers.get("authorization", "").partition(" ")
        token = token.strip()
        if scheme.lower() == "bearer" and tokens_equal(token, settings.admin_token):
            return "pc", "PC", None
        dev = center.authenticate(token) if scheme.lower() == "bearer" else None
        if dev is None:
            raise ApiError(401, "Token ausente ou inválido.", {"WWW-Authenticate": "Bearer"})
        return dev["id"], dev["name"], dev

    async def settings_get(request: Request):
        key, _, _ = require_any(request)
        return JSONResponse({**center.public_prefs(), "check": center.voice_check(key)})

    async def settings_set(request: Request):
        _, name, _ = require_any(request)
        body = await read_json(request)
        try:
            result = center.update_prefs(body, by=name)
        except ValueError as exc:
            raise ApiError(400, str(exc))
        await center.prefs_changed()
        return JSONResponse(result)

    async def voiceprint(request: Request):
        key, name, _ = require_any(request)
        if request.method == "DELETE":
            result = center.clear_voiceprints()
        else:
            body = await read_json(request)
            try:
                result = center.set_voiceprint(key, name, body.get("vectors"))
            except ValueError as exc:
                raise ApiError(400, str(exc))
        await center.prefs_changed()
        return JSONResponse(result)

    async def speak_audio(request: Request):
        """WAV com a voz escolhida no PC: o celular toca exatamente a mesma voz."""
        key, _, _ = require_any(request)
        now = clock()
        recent = [t for t in tts_calls.get(key, []) if now - t < 60]
        if len(recent) >= 40:
            raise ApiError(429, "Muitas falas seguidas. Aguarde um pouco.")
        tts_calls[key] = recent + [now]
        body = await read_json(request)
        p = center.prefs()
        voice = body.get("voice", p["voice"]) if isinstance(body.get("voice", ""), str) else p["voice"]
        rate = body.get("rate", p["rate"])
        rate = rate if isinstance(rate, int) and not isinstance(rate, bool) and -5 <= rate <= 5 else p["rate"]
        try:
            audio = await asyncio.to_thread(tts.synth, str(body.get("text", ""))[:400], voice, rate * 2)
        except TtsError as exc:
            logging.getLogger("jarvis").warning("Voz do PC: %s", exc)
            raise ApiError(503, str(exc))
        return Response(audio, media_type="audio/wav")

    async def widget_weather(request: Request):
        require_any(request)
        city = request.query_params.get("city") or "aqui"
        try:
            return JSONResponse(await center.skills.weather_data(city[:60]))
        except SkillError as exc:
            raise ApiError(503, str(exc))

    async def voice_mics_route(request: Request):
        require_any(request)
        mics = await asyncio.to_thread(voice_mics) if voice_mics else []
        return JSONResponse({"mics": [str(m)[:64] for m in mics][:32]})

    async def voice_enroll_route(request: Request):
        require_admin(request)
        if voice_enroll is None:
            raise ApiError(501, "A gravação da voz no PC só funciona no programa Sexta-Feira.")
        return JSONResponse(await asyncio.to_thread(voice_enroll))

    async def delete_device(request: Request):
        require_admin(request)
        if not await center.revoke_device(request.path_params["device_id"]):
            raise ApiError(404, "Dispositivo não encontrado.")
        return JSONResponse({"ok": True})

    async def activity(request: Request):
        require_admin(request)
        try:
            limit = int(request.query_params.get("limit", "100"))
        except ValueError:
            raise ApiError(400, "limit inválido.")
        return JSONResponse({"activity": center.activity(limit)})

    async def emergency(request: Request):
        require_admin(request)
        return JSONResponse(await center.emergency())

    async def emergency_clear(request: Request):
        require_admin(request)
        return JSONResponse(await center.clear_emergency())

    # -------------------------------------------------------------- WebSockets
    async def ws_device(ws: WebSocket):
        scheme, _, token = ws.headers.get("authorization", "").partition(" ")
        offered = ws.scope.get("subprotocols", [])
        subprotocol = None
        if scheme.lower() != "bearer" and "jarvis.device.v1" in offered:
            # navegadores (app do celular) não enviam cabeçalhos no WebSocket: o token vai no subprotocolo
            scheme, subprotocol = "bearer", "jarvis.device.v1"
            token = next((p[len("jarvis.key."):] for p in offered if p.startswith("jarvis.key.")), "")
        dev = center.authenticate(token.strip()) if scheme.lower() == "bearer" else None
        if dev is None:
            await ws.close(code=4401)
            return
        await ws.accept(subprotocol=subprotocol)
        await center.device_connected(dev, ws)
        try:
            await ws.send_json({"type": "welcome", "device_id": dev["id"], "server_time": clock(),
                                "panic": center.panic})
            while True:
                try:
                    raw = await asyncio.wait_for(ws.receive_text(), timeout=settings.heartbeat_timeout)
                except asyncio.TimeoutError:
                    await ws.close(code=4408)  # sem heartbeat: o dispositivo é dado como offline
                    break
                if len(raw) > MAX_WS_MESSAGE:
                    await ws.close(code=1009)
                    break
                try:
                    msg = json.loads(raw)
                except ValueError:
                    continue
                if not isinstance(msg, dict):
                    continue
                reply = await center.handle_device_message(dev, ws, msg)
                if reply:
                    await ws.send_json(reply)
        except (WebSocketDisconnect, RuntimeError):
            pass
        finally:
            await center.device_disconnected(dev, ws)

    async def ws_panel(ws: WebSocket):
        offered = ws.scope.get("subprotocols", [])
        token = next((p[len("jarvis.key."):] for p in offered if p.startswith("jarvis.key.")), "")
        if "jarvis.auth.v1" not in offered or not token or not tokens_equal(token, settings.admin_token):
            await ws.close(code=4401)
            return
        await ws.accept(subprotocol="jarvis.auth.v1")
        hub.add_panel(ws)
        try:
            await ws.send_json(center.state())
            while True:
                await ws.receive_text()
        except (WebSocketDisconnect, RuntimeError):
            pass
        finally:
            hub.remove_panel(ws)

    # --------------------------------------------------------------- manutenção
    async def maintenance():
        tick = 0
        while True:
            await asyncio.sleep(settings.maintenance_interval)
            tick += 1
            changed = center.expire_stale() > 0
            try:
                changed = await center.tick_reminders() or changed
            except Exception:  # noqa: BLE001 - um lembrete com problema não derruba o Core
                logging.getLogger("jarvis").exception("Falha ao disparar lembretes")
            if ai_client is not None and tick % 6 == 1:
                online = await asyncio.to_thread(ai_client.health)
                if online != center.ai_online:
                    center.ai_online, changed = online, True
            if changed:
                await center.broadcast()

    @contextlib.asynccontextmanager
    async def lifespan(app: Starlette):
        task = asyncio.create_task(maintenance())
        if tts.available:
            async def load_voices():
                try:
                    center.voices = await asyncio.to_thread(tts.voices)
                    await center.broadcast()
                except TtsError as exc:
                    logging.getLogger("jarvis").warning("Vozes do PC indisponíveis: %s", exc)
            asyncio.create_task(load_voices())
        try:
            yield
        finally:
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task

    routes = [
        Route("/", index),
        Route("/health", health),
        Route("/api/pair", pair, methods=["POST"]),
        Route("/api/state", state),
        Route("/api/commands", create_command, methods=["POST"]),
        Route("/api/commands/{cid}/confirm", confirm_command, methods=["POST"]),
        Route("/api/commands/{cid}/cancel", cancel_command, methods=["POST"]),
        Route("/api/pairing", create_pairing, methods=["POST"]),
        Route("/api/remote", remote_status),
        Route("/api/remote/enable", remote_enable, methods=["POST"]),
        Route("/api/voice/event", voice_event, methods=["POST"]),
        Route("/api/voice/mic", voice_mic, methods=["POST"]),
        Route("/api/devices/{device_id}", delete_device, methods=["DELETE"]),
        Route("/api/settings", settings_get),
        Route("/api/settings", settings_set, methods=["POST"]),
        Route("/api/settings/voiceprint", voiceprint, methods=["POST", "DELETE"]),
        Route("/api/tts", speak_audio, methods=["POST"]),
        Route("/api/widgets/weather", widget_weather),
        Route("/api/voice/enroll", voice_enroll_route, methods=["POST"]),
        Route("/api/voice/mics", voice_mics_route),
        Route("/api/device/request", device_request, methods=["POST"]),
        Route("/api/device/commands/{cid}", device_command),
        Route("/api/device/wake", device_wake),
        Route("/api/device/relay", device_relay, methods=["POST", "DELETE"]),
        Route("/api/activity", activity),
        Route("/api/emergency", emergency, methods=["POST"]),
        Route("/api/emergency/clear", emergency_clear, methods=["POST"]),
        WebSocketRoute("/ws/device", ws_device),
        WebSocketRoute("/ws/panel", ws_panel),
        Mount("/app", StaticFiles(directory=str(settings.app_dir), html=True, check_dir=False), name="app"),
        Mount("/m", StaticFiles(directory=str(settings.app_dir), html=True, check_dir=False), name="mobile"),
        Mount("/static", StaticFiles(directory=str(settings.panel_dir), check_dir=False), name="static"),
    ]
    app = Starlette(routes=routes, middleware=[Middleware(SecurityHeaders)], lifespan=lifespan,
                    exception_handlers={ApiError: api_error_handler})
    app.state.center = center
    app.state.settings = settings
    return app
