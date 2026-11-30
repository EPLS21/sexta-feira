"""Ponte entre a voz do PC e a interface: liga/desliga o microfone e repassa o que foi ouvido.

A interface (janela e ilha) pede "ligar microfone" ao Core; o Core chama `VoiceBridge.set(True)`.
Os eventos do reconhecedor viram avisos para a interface (POST /api/voice/event) e o pedido final vira
um comando normal (POST /api/commands) — passa pelas mesmas regras e confirmações de qualquer pedido.
"""
from __future__ import annotations

import threading

from jarvis_windows.gui import ClientError, CoreClient
from jarvis_windows.voice import VoiceError


class VoiceBridge:
    def __init__(self, client: CoreClient, factory):
        self.client, self.factory = client, factory   # factory(on_event) -> ouvinte com start()/stop()
        self.listener = None
        self._lock = threading.Lock()

    @property
    def listening(self) -> bool:
        return self.listener is not None

    def set(self, on: bool) -> dict:
        with self._lock:
            if not on:
                if self.listener is not None:
                    self.listener.stop(timeout=1.0)
                    self.listener = None
                self._post("stopped", "")
                return {"listening": False, "message": "Microfone desligado."}
            if self.listener is not None:
                return {"listening": True, "message": ""}
            try:
                self.listener = self.factory(self._event)
                self.listener.start()
            except VoiceError as exc:
                self.listener = None
                return {"listening": False, "message": str(exc)}
            self._post("listening", "")
            return {"listening": True, "message": "Diga “Sexta-Feira” e o pedido."}

    def _post(self, kind: str, text: str) -> None:
        try:
            self.client._call("POST", "/api/voice/event", {"kind": kind, "text": text})
        except ClientError:
            pass  # a interface só deixa de mostrar o aviso; a voz continua

    def _event(self, kind: str, text: str) -> None:
        if kind == "heard":
            return  # conversa sem a palavra de ativação não sai do reconhecedor
        if kind in ("error", "stopped"):
            self.listener = None
        self._post(kind, text)
        if kind == "command":
            try:
                self.client.submit(text)
            except ClientError as exc:
                self._post("error", str(exc))
