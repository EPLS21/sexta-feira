"""Celular simulado: valida os comandos como um cliente real faria e responde marcando "SIMULADO"."""
from __future__ import annotations

import time
from collections import OrderedDict

from jarvis_protocol import ActionError, actions_for_kind, command_sig_fields, validate, CATALOG
from jarvis_security import signing_key_from_token, verify

from . import __version__


class PhoneSimulator:
    def __init__(self, device_id: str, token: str, clock=time.time, skew_tolerance: float = 300.0):
        self.device_id = device_id
        self._key = signing_key_from_token(token)
        self.clock = clock
        self.skew_tolerance = skew_tolerance
        self.capabilities = actions_for_kind("android")
        self.halted = False
        self.log: list[str] = []
        self._results: OrderedDict[str, dict] = OrderedDict()

    def hello(self) -> dict:
        return {"type": "hello", "capabilities": self.capabilities, "version": f"sim-{__version__}"}

    def handle_message(self, msg: dict) -> list[dict]:
        kind = msg.get("type")
        if kind == "halt":
            self.halted = True
        elif kind == "resume":
            self.halted = False
        elif kind == "welcome":
            self.halted = bool(msg.get("panic"))
        elif kind == "command":
            return self._command(msg)
        return []

    def _fail(self, cid: str, detail: str) -> list[dict]:
        return [{"type": "result", "id": cid, "ok": False, "detail": detail}]

    def _command(self, msg: dict) -> list[dict]:
        cid = msg.get("id")
        if not isinstance(cid, str) or not cid:
            return []
        if cid in self._results:
            return [self._results[cid]]
        if self.halted:
            return self._fail(cid, "Modo de emergência: o simulador não executa comandos.")
        action, params = msg.get("action"), msg.get("params")
        issued, expires = msg.get("issued_at"), msg.get("expires_at")
        if not isinstance(action, str) or not isinstance(params, dict) \
                or not isinstance(issued, (int, float)) or not isinstance(expires, (int, float)):
            return self._fail(cid, "Comando malformado.")
        fields = command_sig_fields(cid, self.device_id, action, params, issued, expires)
        if not verify(self._key, fields, msg.get("sig", "")):
            return self._fail(cid, "Assinatura do comando inválida. Nada foi executado.")
        if self.clock() > expires + self.skew_tolerance:
            return self._fail(cid, "Comando expirado. Nada foi executado.")
        if action not in self.capabilities:
            return self._fail(cid, f"Ação «{action}» não é suportada por este celular.")
        try:
            clean = validate(action, params)
        except ActionError as exc:
            return self._fail(cid, f"Parâmetros recusados: {exc}")
        what = CATALOG[action].template.format(**clean)
        self.log.append(what)
        result = {"type": "result", "id": cid, "ok": True,
                  "detail": f"SIMULADO: {what}. Nada foi feito em um celular de verdade."}
        self._results[cid] = result
        while len(self._results) > 200:
            self._results.popitem(last=False)
        return [{"type": "ack", "id": cid}, result]
