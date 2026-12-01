"""Laço de conexão compartilhado pelos clientes de dispositivo (agente do PC, simulador de celular).

O cliente precisa ter `hello() -> dict` e `handle_message(msg) -> list[dict]`. Este módulo cuida de:
conectar com o token no cabeçalho Authorization, enviar o hello, responder aos comandos, manter o
heartbeat e reconectar sozinho com espera crescente. Requer o pacote `websockets` (>=14).
"""
from __future__ import annotations

import asyncio
import json
import logging

log = logging.getLogger("jarvis.client")

HEARTBEAT_SECONDS = 15.0
MAX_BACKOFF = 30.0
MAX_MESSAGE_BYTES = 65_536


def device_ws_url(core_url: str) -> str:
    return core_url.replace("https://", "wss://", 1).replace("http://", "ws://", 1).rstrip("/") + "/ws/device"


async def _heartbeat(ws, device=None) -> None:
    while True:
        await asyncio.sleep(HEARTBEAT_SECONDS)
        msg = {"type": "ping"}
        extra = getattr(device, "heartbeat_extra", None)
        if extra is not None:
            try:   # ex.: uso de processador/memória do PC para o painel
                msg.update(await asyncio.to_thread(extra))
            except Exception:  # noqa: BLE001
                pass
        await ws.send(json.dumps(msg))


async def serve_forever(device, core_url: str, token: str) -> None:
    try:
        import websockets  # importação tardia: o resto do projeto funciona (e é testado) sem ele
    except ImportError:
        raise SystemExit("O pacote «websockets» não está instalado. Rode install.bat "
                         "(ou: pip install -r requirements.txt) e tente de novo.") from None

    url = device_ws_url(core_url)
    backoff = 1.0
    while True:
        try:
            async with websockets.connect(url, additional_headers={"Authorization": f"Bearer {token}"},
                                          ping_interval=None, max_size=MAX_MESSAGE_BYTES) as ws:
                backoff = 1.0
                log.info("Conectado ao Core.")
                await ws.send(json.dumps(device.hello()))
                heartbeat = asyncio.create_task(_heartbeat(ws, device))
                try:
                    async for raw in ws:
                        try:
                            msg = json.loads(raw)
                        except ValueError:
                            continue
                        if isinstance(msg, dict):
                            for reply in await asyncio.to_thread(device.handle_message, msg):
                                await ws.send(json.dumps(reply))
                finally:
                    heartbeat.cancel()
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001
            log.warning("Sem conexão com o Core (%s). Nova tentativa em %.0f s.", exc, backoff)
        await asyncio.sleep(backoff)
        backoff = min(backoff * 2, MAX_BACKOFF)
