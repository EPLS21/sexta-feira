"""Ponte entre a voz do PC e a interface: liga/desliga o microfone e repassa o que foi ouvido.

A interface (janela e ilha) pede "ligar microfone" ao Core; o Core chama `VoiceBridge.set(True)`.
Os eventos do reconhecedor viram avisos para a interface (POST /api/voice/event) e o pedido final vira
um comando normal (POST /api/commands) — passa pelas mesmas regras e confirmações de qualquer pedido.
"""
from __future__ import annotations

import io
import json
import random
import sys
import threading
import time
import urllib.request
import wave

from jarvis_windows.gui import ClientError, CoreClient
from jarvis_windows.voice import VoiceError, cosine


class VoiceBridge:
    CHECK_TTL = 20.0

    def __init__(self, client: CoreClient, factory, clock=time.monotonic):
        # factory(on_event, verifier) -> ouvinte com start()/stop()/start_enrollment()
        self.client, self.factory, self.clock = client, factory, clock
        self.listener = None
        self._lock = threading.Lock()
        self._check: dict | None = None
        self._check_at = -1e9
        self._call_name = ""
        self.player = _play_wav            # testes trocam

    # ------------------------------------------------- só a voz do dono
    def _voice_check(self) -> dict:
        if self._check is None or self.clock() - self._check_at > self.CHECK_TTL:
            try:
                data = self.client._call("GET", "/api/settings")
                self._check = data.get("check") or {}
                self._call_name = str(data.get("call_name") or "")
                self._check_at = self.clock()
            except ClientError:
                self._check = self._check or {}
        return self._check

    def verify(self, spk) -> bool:
        """True se a voz é do dono (ou se "só a minha voz" estiver desligado)."""
        chk = self._voice_check()
        if not chk.get("only_my_voice") or not chk.get("print"):
            return True
        if not spk:
            return False
        return cosine(spk, chk["print"]) >= float(chk.get("threshold", 0.5))

    def enroll(self) -> dict:
        """Liga o microfone (se preciso) e grava a voz do dono nas próximas 5 frases com "Sexta-Feira"."""
        started = self.set(True)
        if not self.listening:
            return {"ok": False, "message": started.get("message") or "Não consegui ligar o microfone."}
        prompt = self.listener.start_enrollment(self._enrolled)
        self._post("enroll", f"0/5|{prompt}")
        return {"ok": True, "message": f"Diga: “{prompt}”"}

    def _enrolled(self, vectors) -> None:
        try:
            self.client._call("POST", "/api/settings/voiceprint", {"vectors": vectors})
            self._check = None   # recarrega na próxima frase
        except ClientError as exc:
            self._post("error", f"Não consegui salvar a sua voz: {exc}")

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
                mic = ""
                try:
                    mic = str(self.client._call("GET", "/api/settings").get("pc_mic") or "")
                except ClientError:
                    pass
                self.listener = self.factory(self._event, self.verify, mic) if mic else self.factory(self._event, self.verify)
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

    # ------------------------------------------------- palmas e respostas faladas
    REPLIES = ("Às suas ordens, {nome}.", "Pois não, {nome}?", "Estou ouvindo, {nome}.", "Sim, {nome}?")

    def say(self, text: str) -> None:
        """Fala no PC com a voz escolhida nos Ajustes, sem a escuta ouvir a própria voz."""
        def run():
            try:
                req = urllib.request.Request(self.client.base + "/api/tts", method="POST",
                                             data=json.dumps({"text": text}).encode(), headers={
                                                 "Authorization": f"Bearer {self.client.token}",
                                                 "Content-Type": "application/json"})
                with urllib.request.urlopen(req, timeout=20) as resp:
                    audio = resp.read()
            except Exception:  # noqa: BLE001 - sem voz do PC, só mostra na tela
                return
            if self.listener is not None and hasattr(self.listener, "mute"):
                self.listener.mute(_wav_seconds(audio) + 0.4)
            self.player(audio)
        threading.Thread(target=run, daemon=True, name="jarvis-say").start()

    def _event(self, kind: str, text: str) -> None:
        if kind == "heard":
            return  # conversa sem a palavra de ativação não sai do reconhecedor
        if kind == "clap":
            self._voice_check()
            self._post("armed", "")
            self.say(random.choice(self.REPLIES).format(nome=self._call_name or "senhor"))
            return
        if kind in ("error", "stopped"):
            self.listener = None
        self._post(kind, text)
        if kind == "command":
            nome = self._call_name or "senhor"
            try:
                cmd = self.client.submit(text)
            except ClientError as exc:
                self._post("error", str(exc))
                self.say(str(exc))
                return
            st = cmd.get("status")
            if st == "rejected":
                self.say((cmd.get("result") or {}).get("detail") or "Não consegui fazer isso.")
            elif st in ("done", "failed"):   # respostas da própria Sexta-Feira (horas, clima, timers...)
                self.say((cmd.get("result") or {}).get("detail") or "Pronto.")
            elif st == "pending_confirmation":
                self.say(f"Preciso da sua confirmação na tela, {nome}.")
            else:
                self.say(f"Certo, {nome}.")


def _wav_seconds(audio: bytes) -> float:
    try:
        with wave.open(io.BytesIO(audio)) as w:
            return w.getnframes() / float(w.getframerate() or 1)
    except Exception:  # noqa: BLE001
        return 2.0


def _play_wav(audio: bytes) -> None:
    if sys.platform != "win32":
        return
    import winsound
    winsound.PlaySound(audio, winsound.SND_MEMORY)
