"""Device Center: dispositivos, pareamento, fila de comandos, confirmações e emergência."""
from __future__ import annotations

import ipaddress
import json
import logging
import re
import secrets
import time
from typing import Callable

from jarvis_protocol import (CORE, CATALOG, KINDS, Status, command_sig_fields, filter_capabilities,
                             actions_for_kind, fold, summarize, validate)
from jarvis_security import (canonical_text, hash_token, new_pairing_code, new_token, normalize_pairing_code,
                             sign, signing_key_from_hash)

from .config import Settings
from .db import Database
from .hub import Hub
from .interpreter import Interpreter
from .skills import SkillError, Skills

log = logging.getLogger("jarvis.center")


class PairingError(Exception):
    """Código de pareamento inválido, expirado ou já usado."""


class CommandError(Exception):
    """Operação inválida para o estado atual do comando."""


def _slug(name: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")
    return slug[:32] or "dispositivo"


class DeviceCenter:
    def __init__(self, settings: Settings, db: Database, hub: Hub, interpreter: Interpreter,
                 clock: Callable[[], float] = time.time):
        self.settings = settings
        self.db = db
        self.hub = hub
        self.interpreter = interpreter
        self.clock = clock
        self.ai_online: bool | None = None
        self._requests: dict[str, list[float]] = {}
        self.controllers: set[str] = set()  # aparelhos com a interface aberta (recebem o estado ao vivo)
        self.voices: list[dict] = []        # vozes do Windows (preenchidas pelo app quando há TTS)
        self.tts_available = False
        self.skills = Skills(self, clock=clock)
        self.stats: dict[str, dict] = {}     # uso do PC (chega com o batimento do agente)
        if interpreter.context is None:
            interpreter.context = self.skill_context
        row = db.one("SELECT value FROM kv WHERE key='panic'")
        self.panic = bool(row and row["value"] == "1")

    # ------------------------------------------------------------------ util
    def now(self) -> float:
        return self.clock()

    def log(self, kind: str, message: str, *, level: str = "info",
            device_id: str | None = None, command_id: str | None = None) -> None:
        self.db.execute("INSERT INTO activity(ts,level,kind,device_id,command_id,message) VALUES(?,?,?,?,?,?)",
                        (self.now(), level, kind, device_id, command_id, message))
        log.log(logging.WARNING if level == "warning" else logging.INFO, "%s: %s", kind, message)

    def activity(self, limit: int = 100) -> list[dict]:
        return self.db.query("SELECT * FROM activity ORDER BY id DESC LIMIT ?", (max(1, min(limit, 500)),))

    # --------------------------------------------------------------- pareamento
    def create_pairing(self) -> dict:
        code = new_pairing_code()
        now = self.now()
        expires = now + self.settings.pairing_ttl
        self.db.execute("INSERT INTO pairing(code_hash,created_at,expires_at) VALUES(?,?,?)",
                        (hash_token(code), now, expires))
        self.log("pairing", "Código de pareamento criado.")
        return {"code": code, "expires_at": expires, "expires_in": self.settings.pairing_ttl}

    def pair(self, code: str, name: str, kind: str, capabilities: object, aliases: object) -> dict:
        norm = normalize_pairing_code(code)
        if not norm:
            raise PairingError("Código inválido.")
        name = str(name)
        if any(ord(c) < 32 or ord(c) == 127 for c in name):  # antes de normalizar espaços
            raise PairingError("O nome do dispositivo não pode ter caracteres de controle.")
        name = " ".join(name.split())
        if not 1 <= len(name) <= 40:
            raise PairingError("Nome do dispositivo deve ter de 1 a 40 caracteres.")
        if kind not in KINDS:
            raise PairingError("Tipo de dispositivo inválido.")
        now = self.now()
        # consumo atômico: só um dispositivo consegue usar o código
        used = self.db.execute("UPDATE pairing SET used=1 WHERE code_hash=? AND used=0 AND expires_at>?",
                               (hash_token(norm), now))
        if not used:
            raise PairingError("Código inválido, expirado ou já usado.")
        token = new_token()
        base = slug = _slug(name)
        n = 2
        while self.db.one("SELECT 1 AS x FROM devices WHERE id=?", (slug,)):
            slug, n = f"{base}-{n}", n + 1
        caps = filter_capabilities(kind, capabilities) or []
        alias_list = [a.strip()[:40] for a in aliases if isinstance(a, str) and a.strip()][:8] \
            if isinstance(aliases, list) else []
        self.db.execute(
            "INSERT INTO devices(id,name,kind,aliases,capabilities,token_hash,created_at) VALUES(?,?,?,?,?,?,?)",
            (slug, name, kind, json.dumps(alias_list), json.dumps(caps), hash_token(token), now))
        self.log("pairing", f"Dispositivo «{name}» ({kind}) pareado.", device_id=slug)
        return {"device_id": slug, "token": token, "capabilities": caps}

    def authenticate(self, token: str) -> dict | None:
        if not token:
            return None
        row = self.db.one("SELECT * FROM devices WHERE token_hash=? AND revoked=0", (hash_token(token),))
        return self._device_row(row) if row else None

    async def revoke_device(self, device_id: str) -> bool:
        changed = self.db.execute("UPDATE devices SET revoked=1 WHERE id=? AND revoked=0", (device_id,))
        if not changed:
            return False
        self.db.execute("UPDATE commands SET status=?, updated_at=?, result=? WHERE target=? AND status IN (?,?,?,?)",
                        (Status.CANCELLED, self.now(), json.dumps({"ok": False, "detail": "Dispositivo removido."}),
                         device_id, *Status.OPEN))
        self.log("pairing", "Dispositivo removido.", level="warning", device_id=device_id)
        conn = self.hub._devices.get(device_id)  # derruba a conexão ativa
        if conn is not None:
            try:
                await conn.ws.close(code=4403)
            except Exception:
                pass
        await self.broadcast()
        return True

    @staticmethod
    def _device_row(row: dict) -> dict:
        row = dict(row)
        row["aliases"] = json.loads(row["aliases"])
        row["capabilities"] = json.loads(row["capabilities"])
        return row

    def list_devices(self) -> list[dict]:
        counts = {r["target"]: r["n"] for r in self.db.query(
            "SELECT target, COUNT(*) AS n FROM commands WHERE status IN (?,?) AND target IS NOT NULL GROUP BY target",
            (Status.QUEUED, Status.SENT))}
        out = []
        for row in self.db.query("SELECT * FROM devices WHERE revoked=0 ORDER BY created_at"):
            d = self._device_row(row)
            online = self.hub.is_online(d["id"], self.settings.heartbeat_timeout)
            out.append({"id": d["id"], "name": d["name"], "kind": d["kind"], "aliases": d["aliases"],
                        "capabilities": d["capabilities"], "online": online,
                        "last_seen": self.hub.last_seen(d["id"]) or d["last_seen"],
                        "queued": counts.get(d["id"], 0)})
        return out

    # ----------------------------------------------------------------- comandos
    def _command(self, row: dict) -> dict:
        params = json.loads(row["params"])
        target = self.db.one("SELECT name FROM devices WHERE id=?", (row["target"],)) if row["target"] else None
        return {"id": row["id"], "created_at": row["created_at"], "updated_at": row["updated_at"],
                "text": row["text"], "action": row["action"], "params": params,
                "summary": summarize(row["action"], params), "target": row["target"],
                "target_name": target["name"] if target else None, "status": row["status"],
                "sensitive": bool(row["sensitive"]), "source": row["source"], "origin": row["origin"],
                "expires_at": row["expires_at"], "result": json.loads(row["result"]) if row["result"] else None}

    def get_command(self, cid: str) -> dict | None:
        row = self.db.one("SELECT * FROM commands WHERE id=?", (cid,))
        return self._command(row) if row else None

    def recent_commands(self, limit: int = 40) -> list[dict]:
        rows = self.db.query("SELECT * FROM commands ORDER BY created_at DESC, rowid DESC LIMIT ?", (limit,))
        return [self._command(r) for r in rows]

    async def submit(self, text: str, target: str | None = None, origin: str = "panel") -> dict:
        text = " ".join(str(text).split())
        if not text:
            raise ValueError("Digite um pedido.")
        if len(text) > 500:
            raise ValueError("O pedido pode ter no máximo 500 caracteres.")
        now = self.now()
        cid = secrets.token_hex(6)
        interp = None
        if self.panic:
            status, result = Status.REJECTED, {"ok": False, "detail": "Modo de emergência ativo. Libere-o no painel."}
        else:
            interp = await self.interpreter.interpret(text, self.list_devices(), explicit_target=target)
            if interp.error:
                status = Status.REJECTED
                result = {"ok": False, "detail": interp.error, "candidates": interp.candidates}
            elif CATALOG[interp.action].platforms == (CORE,):
                try:   # a própria Sexta-Feira responde (horas, clima, timers...)
                    answer = await self.skills.run(interp.action, interp.params, origin)
                    status, result = Status.DONE, {"ok": True, "detail": answer}
                except SkillError as exc:
                    status, result = Status.FAILED, {"ok": False, "detail": str(exc)}
            else:
                status = Status.PENDING_CONFIRMATION if CATALOG[interp.action].sensitive else Status.QUEUED
                result = None
        sensitive = bool(interp and interp.action and CATALOG[interp.action].sensitive and not interp.error)
        ttl = self.settings.confirm_ttl if status == Status.PENDING_CONFIRMATION else self.settings.command_ttl
        self.db.execute(
            "INSERT INTO commands(id,created_at,updated_at,text,action,params,target,status,sensitive,source,origin,"
            "issued_at,expires_at,result) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (cid, now, now, text, interp.action if interp else None,
             json.dumps(interp.params if interp else {}, ensure_ascii=False),
             interp.target if interp else None, status, int(sensitive),
             interp.source if interp else "regras", origin, now,
             now + ttl if status in Status.OPEN else None, json.dumps(result) if result else None))
        self.log("command", f"«{text}» -> {status}" + (f" ({summarize(interp.action, interp.params)})"
                 if interp and interp.action else ""), command_id=cid, device_id=interp.target if interp else None,
                 level="warning" if status == Status.REJECTED else "info")
        await self.broadcast()
        if status == Status.QUEUED:
            await self._dispatch(cid)
        return self.get_command(cid)

    async def confirm(self, cid: str, approve: bool) -> dict:
        cmd = self.get_command(cid)
        if cmd is None:
            raise KeyError(cid)
        self.expire_stale()
        cmd = self.get_command(cid)
        if cmd["status"] != Status.PENDING_CONFIRMATION:
            raise CommandError("Este comando não está aguardando confirmação.")
        now = self.now()
        if approve:
            if self.panic:
                raise CommandError("Modo de emergência ativo.")
            self.db.execute("UPDATE commands SET status=?, issued_at=?, expires_at=?, updated_at=? WHERE id=?",
                            (Status.QUEUED, now, now + self.settings.sensitive_ttl, now, cid))
            self.log("command", "Comando sensível confirmado.", command_id=cid, device_id=cmd["target"])
        else:
            self._finish(cid, Status.CANCELLED, {"ok": False, "detail": "Recusado pelo usuário."})
            self.log("command", "Comando sensível recusado.", command_id=cid, device_id=cmd["target"])
        await self.broadcast()
        if approve:
            await self._dispatch(cid)
        return self.get_command(cid)

    async def cancel(self, cid: str) -> dict:
        cmd = self.get_command(cid)
        if cmd is None:
            raise KeyError(cid)
        if cmd["status"] not in (Status.PENDING_CONFIRMATION, Status.QUEUED):
            raise CommandError("Só dá para cancelar comandos que ainda não foram enviados.")
        self._finish(cid, Status.CANCELLED, {"ok": False, "detail": "Cancelado pelo usuário."})
        self.log("command", "Comando cancelado.", command_id=cid, device_id=cmd["target"])
        await self.broadcast()
        return self.get_command(cid)

    def _finish(self, cid: str, status: str, result: dict) -> None:
        self.db.execute("UPDATE commands SET status=?, result=?, updated_at=? WHERE id=?",
                        (status, json.dumps(result, ensure_ascii=False), self.now(), cid))

    def _signed_message(self, row: dict) -> dict | None:
        dev = self.db.one("SELECT token_hash FROM devices WHERE id=? AND revoked=0", (row["target"],))
        if dev is None:
            return None
        params = json.loads(row["params"])
        fields = command_sig_fields(row["id"], row["target"], row["action"], params,
                                    row["issued_at"], row["expires_at"])
        sig = sign(signing_key_from_hash(dev["token_hash"]), fields)
        return {"type": "command", "id": row["id"], "action": row["action"], "params": params,
                "issued_at": fields["issued_at"], "expires_at": fields["expires_at"], "sig": sig,
                "canon": canonical_text(fields)}

    async def _dispatch(self, cid: str) -> bool:
        if self.panic:
            return False
        row = self.db.one("SELECT * FROM commands WHERE id=? AND status IN (?,?)", (cid, Status.QUEUED, Status.SENT))
        if row is None or not row["target"]:
            return False
        if not self.hub.is_online(row["target"], self.settings.heartbeat_timeout):
            return False
        msg = self._signed_message(row)
        if msg is None or not await self.hub.send_device(row["target"], msg):
            return False
        self.db.execute("UPDATE commands SET status=?, updated_at=? WHERE id=? AND status=?",
                        (Status.SENT, self.now(), cid, Status.QUEUED))
        self.log("command", "Comando enviado ao dispositivo.", command_id=cid, device_id=row["target"])
        await self.broadcast()
        return True

    async def deliver_pending(self, device_id: str) -> int:
        self.expire_stale()
        rows = self.db.query("SELECT id FROM commands WHERE target=? AND status IN (?,?) ORDER BY created_at, rowid",
                             (device_id, Status.QUEUED, Status.SENT))
        sent = 0
        for row in rows:
            if await self._dispatch(row["id"]):
                sent += 1
        return sent

    def expire_stale(self) -> int:
        now = self.now()
        changed = 0
        stale = self.db.query("SELECT id, status FROM commands WHERE status IN (?,?,?) AND expires_at IS NOT NULL "
                              "AND expires_at < ?", (Status.PENDING_CONFIRMATION, Status.QUEUED, Status.SENT, now))
        for row in stale:
            detail = ("Confirmação não recebida a tempo." if row["status"] == Status.PENDING_CONFIRMATION
                      else "O dispositivo não executou a tempo (comando expirou).")
            self._finish(row["id"], Status.EXPIRED, {"ok": False, "detail": detail})
            self.log("command", detail, level="warning", command_id=row["id"])
            changed += 1
        hung = self.db.query("SELECT id FROM commands WHERE status=? AND updated_at < ?",
                             (Status.ACKED, now - self.settings.exec_timeout))
        for row in hung:
            self._finish(row["id"], Status.FAILED, {"ok": False, "detail": "O dispositivo não informou o resultado."})
            self.log("command", "Sem resultado do dispositivo.", level="warning", command_id=row["id"])
            changed += 1
        return changed

    # ---------------------------------------------------------- mensagens de dispositivo
    async def device_connected(self, dev: dict, ws) -> None:
        await self.hub.attach_device(dev["id"], ws)
        self.db.execute("UPDATE devices SET last_seen=? WHERE id=?", (self.now(), dev["id"]))
        self.log("device", f"«{dev['name']}» conectou.", device_id=dev["id"])
        await self.broadcast()

    async def device_disconnected(self, dev: dict, ws) -> None:
        if self.hub.detach_device(dev["id"], ws):
            self.controllers.discard(dev["id"])
            self.db.execute("UPDATE devices SET last_seen=? WHERE id=?", (self.now(), dev["id"]))
            self.log("device", f"«{dev['name']}» desconectou.", device_id=dev["id"])
            await self.broadcast()

    async def handle_device_message(self, dev: dict, ws, msg: dict) -> dict | None:
        self.hub.touch(dev["id"], ws)
        kind = msg.get("type")
        cid = msg.get("id") if isinstance(msg.get("id"), str) else ""
        if kind == "ping":
            stats = msg.get("stats")
            if dev["kind"] == "windows" and isinstance(stats, dict):
                clean = {k: float(v) for k, v in stats.items()
                         if k in ("cpu", "mem", "mem_total_gb", "mem_used_gb", "disk", "battery")
                         and isinstance(v, (int, float)) and not isinstance(v, bool) and 0 <= v <= 10_000}
                self.stats[dev["id"]] = {**clean, "at": self.now()}
                await self.broadcast()
            return {"type": "pong", "server_time": self.now()}
        if kind == "hello":
            caps = filter_capabilities(dev["kind"], msg.get("capabilities"))
            if caps:
                self.db.execute("UPDATE devices SET capabilities=? WHERE id=?", (json.dumps(caps), dev["id"]))
            if msg.get("controller") is True:
                self.controllers.add(dev["id"])
            if dev["kind"] == "windows" and "wake_macs" in msg:
                self._store_wake_macs(dev, msg.get("wake_macs"))
            msg_settings = self.device_settings_message()
            if msg_settings["voice"] or msg_settings["rate"]:   # o agente já começa com a voz padrão
                await self.hub.send_device(dev["id"], msg_settings)
            await self.broadcast()
            await self.deliver_pending(dev["id"])
        elif kind == "ack" and cid:
            changed = self.db.execute("UPDATE commands SET status=?, updated_at=? WHERE id=? AND target=? AND status=?",
                                      (Status.ACKED, self.now(), cid, dev["id"], Status.SENT))
            if changed:
                await self.broadcast()
        elif kind == "request":
            return await self._device_request(dev, msg)
        elif kind == "result" and cid:
            ok = bool(msg.get("ok"))
            detail = str(msg.get("detail", ""))[:2000]
            row = self.db.one("SELECT status FROM commands WHERE id=? AND target=?", (cid, dev["id"]))
            if row and row["status"] in (Status.SENT, Status.ACKED):
                self._finish(cid, Status.DONE if ok else Status.FAILED, {"ok": ok, "detail": detail})
                self.log("command", ("Concluído: " if ok else "Falhou: ") + detail[:200],
                         level="info" if ok else "warning", command_id=cid, device_id=dev["id"])
                await self.broadcast()
        return None

    REQUESTS_PER_MINUTE = 20

    async def _device_request(self, dev: dict, msg: dict) -> dict:
        """Um dispositivo pareado (ex.: o celular, por voz) pede um comando. Ações sensíveis ficam aguardando
        confirmação no PC; o celular não confirma nada."""
        rid = msg.get("rid") if isinstance(msg.get("rid"), str) else ""
        reply = {"type": "request_result", "rid": rid[:64]}
        now = self.now()
        recent = [t for t in self._requests.get(dev["id"], []) if now - t < 60]
        if len(recent) >= self.REQUESTS_PER_MINUTE:
            self._requests[dev["id"]] = recent
            return {**reply, "ok": False, "status": "rejected", "detail": "Muitos pedidos seguidos. Aguarde um minuto."}
        self._requests[dev["id"]] = recent + [now]
        text = msg.get("text")
        target = msg.get("target") if isinstance(msg.get("target"), str) and msg.get("target") else None
        if not isinstance(text, str):
            return {**reply, "ok": False, "status": "rejected", "detail": "Pedido vazio."}
        try:
            cmd = await self.submit(text, target, origin=dev["id"])
        except ValueError as exc:
            return {**reply, "ok": False, "status": "rejected", "detail": str(exc)}
        detail = (cmd.get("result") or {}).get("detail")
        if cmd["status"] == Status.PENDING_CONFIRMATION:
            detail = "Ação sensível: confirme no PC para executar."
        return {**reply, "ok": cmd["status"] != Status.REJECTED, "status": cmd["status"], "id": cmd["id"],
                "summary": cmd.get("summary"), "target_name": cmd.get("target_name"), "detail": detail}

    # ------------------------------------------------------------ ligar o PC (Wake-on-LAN)
    # O PC desligado não tem Core. Por isso o Core entrega, enquanto o PC está ligado, o que os celulares
    # precisam para ligá-lo depois: o MAC da placa de rede, uma chave e o endereço do celular que fica em
    # casa (retransmissor). O retransmissor só aceita pedidos assinados com essa chave e só sabe fazer uma
    # coisa: mandar o "pacote mágico" na rede de casa.
    _MAC = re.compile(r"^[0-9A-F]{2}(?:[:-][0-9A-F]{2}){5}$")

    def _kv_get(self, key: str) -> str | None:
        row = self.db.one("SELECT value FROM kv WHERE key=?", (key,))
        return row["value"] if row else None

    def _kv_set(self, key: str, value: str) -> None:
        self.db.execute("INSERT INTO kv(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                        (key, value))

    def _store_wake_macs(self, dev: dict, macs: object) -> None:
        if not isinstance(macs, list):
            return
        clean = []
        for m in macs[:4]:
            if isinstance(m, str) and self._MAC.match(m.strip().upper()):
                mac = m.strip().upper().replace("-", ":")
                if mac not in clean and mac != "00:00:00:00:00:00":
                    clean.append(mac)
        if clean:
            self._kv_set("wake_pc", json.dumps({"device_id": dev["id"], "name": dev["name"], "macs": clean}))

    def wake_key(self) -> str:
        key = self._kv_get("wake_key")
        if not key:
            key = secrets.token_hex(32)
            self._kv_set("wake_key", key)
        return key

    @staticmethod
    def _tailscale_address(address: object) -> str | None:
        """Só endereços da rede Tailscale (100.64.0.0/10 ou fd7a:115c:a1e0::/48): o retransmissor nunca fica
        exposto na internet nem na rede local."""
        try:
            ip = ipaddress.ip_address(str(address).strip())
        except ValueError:
            return None
        nets = (ipaddress.ip_network("100.64.0.0/10"), ipaddress.ip_network("fd7a:115c:a1e0::/48"))
        return str(ip) if any(ip in n for n in nets) else None

    def register_relay(self, dev: dict, address: object, port: object) -> dict:
        if dev["kind"] != "android":
            raise ValueError("Só um celular pode ser o retransmissor.")
        ip = self._tailscale_address(address)
        if ip is None:
            raise ValueError("O retransmissor precisa de um endereço do Tailscale (100.x.y.z). "
                             "Ligue o Tailscale neste celular.")
        if not isinstance(port, int) or not 1024 <= port <= 65535:
            raise ValueError("Porta inválida.")
        self._kv_set("wake_relay", json.dumps({"device_id": dev["id"], "name": dev["name"], "address": ip,
                                               "port": port, "updated_at": self.now()}))
        self.log("device", f"«{dev['name']}» agora liga o PC à distância (retransmissor).", device_id=dev["id"])
        return {"ok": True, "key": self.wake_key(), **self.wake_config(dev)}

    def unregister_relay(self, dev: dict) -> bool:
        relay = json.loads(self._kv_get("wake_relay") or "null")
        if not relay or relay.get("device_id") != dev["id"]:
            return False
        self.db.execute("DELETE FROM kv WHERE key='wake_relay'")
        self.log("device", f"«{dev['name']}» deixou de ser o retransmissor.", device_id=dev["id"])
        return True

    def wake_config(self, dev: dict) -> dict:
        if dev["kind"] != "android":
            raise ValueError("Só os celulares ligam o PC à distância.")
        pc = json.loads(self._kv_get("wake_pc") or "null")
        relay = json.loads(self._kv_get("wake_relay") or "null")
        if relay:
            alive = self.db.one("SELECT 1 FROM devices WHERE id=? AND revoked=0", (relay["device_id"],))
            relay = relay if alive else None
        host = relay["address"] if relay else None
        if host and ":" in host:
            host = f"[{host}]"
        return {"pc_name": pc["name"] if pc else None, "macs": pc["macs"] if pc else [],
                "key": self.wake_key(), "relay_name": relay["name"] if relay else None,
                "relay_url": f"http://{host}:{relay['port']}" if relay else None,
                "is_relay": bool(relay and relay["device_id"] == dev["id"])}

    def device_command(self, dev: dict, cid: str) -> dict | None:
        """Situação de um comando pedido por este celular (para ele falar o resultado)."""
        cmd = self.get_command(cid)
        if cmd is None or cmd["origin"] != dev["id"]:
            return None
        detail = (cmd.get("result") or {}).get("detail")
        if cmd["status"] == Status.PENDING_CONFIRMATION:
            detail = "Ação sensível: confirme no PC para executar."
        return {"id": cmd["id"], "status": cmd["status"], "summary": cmd["summary"],
                "target_name": cmd["target_name"], "detail": detail}

    # ------------------------------------------------------ ajustes compartilhados (PC + celulares)
    # Mudou no celular, muda no PC (e vice-versa). "Animações reduzidas" fica em cada aparelho.
    STRICTNESS = {"baixo": 0.52, "medio": 0.60, "alto": 0.68}   # medido com 8 vozes (ver testes)
    DEFAULT_PREFS = {"call_name": "", "voice": "", "rate": 0, "only_my_voice": False, "strictness": "medio",
                     "music_provider": "youtube_music", "city": "São Paulo", "water_every": 0, "stretch_every": 0,
                     "shortcuts": {}, "snippets": {}, "pc_mic": ""}

    def prefs(self) -> dict:
        data = json.loads(self._kv_get("prefs") or "{}")
        out = {**self.DEFAULT_PREFS, **{k: v for k, v in data.items() if k in self.DEFAULT_PREFS}}
        out["prints"] = data.get("prints", {}) if isinstance(data.get("prints"), dict) else {}
        return out

    def _save_prefs(self, p: dict) -> None:
        self._kv_set("prefs", json.dumps(p))

    def update_prefs(self, changes: object, by: str) -> dict:
        if not isinstance(changes, dict):
            raise ValueError("Ajustes inválidos.")
        p = self.prefs()
        for key, value in changes.items():
            if key == "call_name":
                value = " ".join(str(value).split())[:30]
                if any(ord(ch) < 32 for ch in value):
                    raise ValueError("Nome inválido.")
            elif key == "voice":
                value = str(value)[:80]
                names = {v["name"] for v in self.voices}
                if value and names and value not in names:
                    raise ValueError("Essa voz não está instalada no PC.")
            elif key == "rate":
                if not isinstance(value, int) or isinstance(value, bool) or not -5 <= value <= 5:
                    raise ValueError("Velocidade vai de -5 a 5.")
            elif key == "only_my_voice":
                value = bool(value)
                if value and not p["prints"]:
                    raise ValueError("Grave a sua voz primeiro.")
            elif key == "strictness":
                if value not in self.STRICTNESS:
                    raise ValueError("Rigor inválido.")
            elif key == "music_provider":
                if value not in ("youtube_music", "spotify", "youtube", "deezer", "browser"):
                    raise ValueError("Escolha onde tocar: YouTube Music, Spotify, YouTube, Deezer ou navegador.")
            elif key == "city":
                value = " ".join(str(value).split())[:60]
                if not value:
                    raise ValueError("Diga a sua cidade.")
            elif key in ("water_every", "stretch_every"):
                if not isinstance(value, int) or isinstance(value, bool) or not 0 <= value <= 240:
                    raise ValueError("Intervalo inválido (0 a 240 minutos).")
            elif key == "pc_mic":
                value = str(value)[:64]
                if any(ord(c) < 32 for c in value):
                    raise ValueError("Microfone inválido.")
            elif key == "shortcuts":
                value = self._clean_shortcuts(value)
            elif key == "snippets":
                value = self._clean_snippets(value)
            else:
                raise ValueError(f"Ajuste desconhecido: {key}.")
            p[key] = value
        self._save_prefs(p)
        self.log("settings", f"Ajustes alterados ({', '.join(changes)}) por {by}.")
        return self.public_prefs()

    _HTTPS = re.compile(r"^https://[A-Za-z0-9.-]+(?::\d{1,5})?(?:/[^\s\x00-\x1f\"<>`]*)?$")

    @staticmethod
    def _key(name: object) -> str:
        key = " ".join(fold(str(name)).lower().split())
        key = re.sub(r"^(?:o|a|os|as|meu|minha|meus|minhas) ", "", key)
        if not key or len(key) > 40 or any(ord(c) < 32 for c in key):
            raise ValueError("Nome inválido (até 40 letras).")
        return key

    def _clean_shortcuts(self, value: object) -> dict:
        """Ensinar a abrir: nome → site (https) ou pasta do PC."""
        if not isinstance(value, dict) or len(value) > 50:
            raise ValueError("Atalhos inválidos.")
        out = {}
        for name, item in value.items():
            if not isinstance(item, dict):
                raise ValueError("Atalho inválido.")
            kind, target = item.get("kind"), str(item.get("target", "")).strip()
            if kind == "site":
                if not target.startswith("https://"):
                    target = "https://" + target.removeprefix("http://")
                if not self._HTTPS.match(target) or len(target) > 400:
                    raise ValueError(f"Endereço inválido para «{name}».")
            elif kind == "folder":
                if not (re.match(r"^[A-Za-z]:\\", target) or target.startswith("\\\\")) or len(target) > 260:
                    raise ValueError(f"Pasta inválida para «{name}» (ex.: D:\\Projetos).")
            else:
                raise ValueError("Tipo de atalho inválido.")
            label = " ".join(str(item.get("label") or name).split())[:40]
            out[self._key(name)] = {"kind": kind, "target": target, "label": label}
        return out

    def _clean_snippets(self, value: object) -> dict:
        """Textos rápidos: «copia meu pix» copia o texto guardado no PC."""
        if not isinstance(value, dict) or len(value) > 50:
            raise ValueError("Textos rápidos inválidos.")
        out = {}
        for name, text in value.items():
            text = str(text).strip()
            if not text or len(text) > 1000:
                raise ValueError(f"O texto de «{name}» deve ter de 1 a 1000 caracteres.")
            out[self._key(name)] = text
        return out

    @staticmethod
    def _unit(vec: list[float]) -> list[float]:
        norm = sum(x * x for x in vec) ** 0.5
        return [x / norm for x in vec] if norm > 0 else vec

    def set_voiceprint(self, key: str, name: str, vectors: object) -> dict:
        """Grava a voz do dono: média (normalizada) dos vetores de locutor das frases gravadas."""
        if not isinstance(vectors, list) or not 3 <= len(vectors) <= 12:
            raise ValueError("Grave de 3 a 12 frases.")
        dims = {len(v) for v in vectors if isinstance(v, list)}
        if len(dims) != 1 or not 32 <= next(iter(dims)) <= 1024:
            raise ValueError("Gravação inválida.")
        try:
            units = [self._unit([float(x) for x in v]) for v in vectors]
        except (TypeError, ValueError):
            raise ValueError("Gravação inválida.") from None
        mean = self._unit([sum(col) / len(units) for col in zip(*units)])
        p = self.prefs()
        p["prints"][key] = {"vec": [round(x, 6) for x in mean], "n": len(units), "name": name[:40],
                            "at": self.now()}
        self._save_prefs(p)
        self.log("settings", f"Voz do dono gravada em {name}.")
        return self.public_prefs()

    def clear_voiceprints(self) -> dict:
        p = self.prefs()
        p["prints"], p["only_my_voice"] = {}, False
        self._save_prefs(p)
        self.log("settings", "Voz do dono apagada.", level="warning")
        return self.public_prefs()

    def voice_check(self, key: str) -> dict:
        """O que o ouvinte (PC ou celular) precisa para conferir se é a voz do dono."""
        p = self.prefs()
        prints = p["prints"]
        mine = prints.get(key) or (max(prints.values(), key=lambda x: x.get("at", 0)) if prints else None)
        return {"only_my_voice": bool(p["only_my_voice"] and mine), "threshold": self.STRICTNESS[p["strictness"]],
                "print": mine["vec"] if mine else None, "voice": p["voice"], "rate": p["rate"]}

    def device_settings_message(self) -> dict:
        p = self.prefs()
        return {"type": "settings", "voice": p["voice"], "rate": p["rate"]}

    async def prefs_changed(self) -> None:
        await self.hub.broadcast_devices(self.device_settings_message())
        await self.broadcast()

    def skill_context(self) -> dict:
        p = self.prefs()
        return {"music_provider": p.get("music_provider"), "shortcuts": p.get("shortcuts") or {},
                "snippets": p.get("snippets") or {}}

    async def tick_reminders(self) -> bool:
        """Timers, lembretes e bem-estar que venceram: avisa no PC (falando) e nos celulares (notificação)."""
        messages = [("⏰ " + ("Acabou o tempo!" if r["kind"] == "timer" and r["text"] in ("Timer", "Foco")
                              else ("Timer: " if r["kind"] == "timer" else "Lembrete: ") + r["text"]))
                    for r in self.skills.due()]
        messages += self.skills.wellness_due()
        for text in messages:
            self.log("skills", text)
            for dev in self.list_devices():
                if not dev["online"]:
                    continue
                if "notify" in dev["capabilities"]:
                    await self.submit_action("notify", {"text": text[:200]}, dev["id"], "lembrete")
                if dev["kind"] == "windows" and "speak" in dev["capabilities"]:
                    await self.submit_action("speak", {"text": text.lstrip("⏰💧 ")[:300]}, dev["id"], "lembrete")
        return bool(messages)

    async def submit_action(self, action: str, params: dict, target: str, origin: str) -> dict:
        """Comando criado pela própria Sexta-Feira (lembretes, rotinas), sem passar pelo interpretador."""
        params = validate(action, params)
        now = self.now()
        cid = secrets.token_hex(6)
        text = summarize(action, params)
        self.db.execute(
            "INSERT INTO commands(id,created_at,updated_at,text,action,params,target,status,sensitive,source,origin,"
            "issued_at,expires_at,result) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (cid, now, now, text, action, json.dumps(params, ensure_ascii=False), target, Status.QUEUED, 0,
             "rotina", origin, now, now + self.settings.command_ttl, None))
        await self._dispatch(cid)
        return self.get_command(cid)

    def public_prefs(self) -> dict:
        p = self.prefs()
        prints = [{"key": k, "name": v.get("name", k), "n": v.get("n", 0)} for k, v in p["prints"].items()]
        notes = json.loads(self._kv_get("notes") or "[]")[:20]
        return {**{k: p[k] for k in self.DEFAULT_PREFS}, "prints": prints, "voices": self.voices,
                "tts": self.tts_available, "reminders": self.skills.pending()[:20], "notes": notes}

    # ---------------------------------------------------------------- emergência
    async def emergency(self) -> dict:
        self.panic = True
        self.db.execute("INSERT INTO kv(key,value) VALUES('panic','1') ON CONFLICT(key) DO UPDATE SET value='1'")
        self.db.execute("UPDATE commands SET status=?, updated_at=?, result=? WHERE status IN (?,?)",
                        (Status.CANCELLED, self.now(),
                         json.dumps({"ok": False, "detail": "Cancelado pelo botão de emergência."}),
                         Status.PENDING_CONFIRMATION, Status.QUEUED))
        self.log("security", "BOTÃO DE EMERGÊNCIA acionado.", level="warning")
        await self.hub.broadcast_devices({"type": "halt", "reason": "emergency"})
        await self.broadcast()
        return {"panic": True}

    async def clear_emergency(self) -> dict:
        self.panic = False
        self.db.execute("INSERT INTO kv(key,value) VALUES('panic','0') ON CONFLICT(key) DO UPDATE SET value='0'")
        self.log("security", "Modo de emergência liberado.", level="warning")
        await self.hub.broadcast_devices({"type": "resume"})
        await self.broadcast()
        return {"panic": False}

    # -------------------------------------------------------------------- estado
    def ai_status(self) -> dict:
        s = self.settings
        return {"enabled": bool(s.ai_enabled), "model": s.ai_model, "online": self.ai_online}

    def state(self) -> dict:
        self.expire_stale()
        return {"type": "state", "server_time": self.now(), "panic": self.panic, "settings": self.public_prefs(),
                "stats": {k: v for k, v in self.stats.items() if self.now() - v["at"] < 90},
                "devices": self.list_devices(), "commands": self.recent_commands(40), "ai": self.ai_status(),
                "actions": {k: actions_for_kind(k) for k in KINDS}}

    async def broadcast(self) -> None:
        state = self.state()
        await self.hub.broadcast_panels(state)
        for dev_id in list(self.controllers):
            if not await self.hub.send_device(dev_id, state):
                self.controllers.discard(dev_id)
