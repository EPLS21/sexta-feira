"""Vozes do PC (Windows SAPI) para a Sexta-Feira falar igual no PC e no celular.

O PC gera o áudio (WAV) com a voz escolhida; o celular toca o mesmo arquivo. Um único processo do
PowerShell fica aberto para não pagar ~1 s de inicialização a cada frase. O texto vai como dado (JSON),
nunca como código, e o nome da voz precisa estar entre as vozes instaladas.
"""
from __future__ import annotations

import base64
import hashlib
import json
import logging
import os
import queue
import subprocess
import sys
import tempfile
import threading
from collections import OrderedDict
from pathlib import Path

log = logging.getLogger("jarvis.tts")

_WORKER = r"""
Add-Type -AssemblyName System.Speech
[Console]::InputEncoding = [Text.Encoding]::UTF8
[Console]::OutputEncoding = [Text.Encoding]::UTF8
$s = New-Object System.Speech.Synthesis.SpeechSynthesizer
while ($true) {
  $line = [Console]::In.ReadLine()
  if ($line -eq $null) { break }
  try {
    $req = $line | ConvertFrom-Json
    if ($req.op -eq 'voices') {
      $v = @($s.GetInstalledVoices() | Where-Object { $_.Enabled } | ForEach-Object {
        [pscustomobject]@{ name = $_.VoiceInfo.Name; lang = $_.VoiceInfo.Culture.Name; gender = [string]$_.VoiceInfo.Gender } })
      [Console]::Out.WriteLine((ConvertTo-Json -InputObject @{ ok = $true; voices = $v } -Compress -Depth 4))
    } else {
      if ($req.voice) { $s.SelectVoice([string]$req.voice) }
      else { try { $s.SelectVoiceByHints([System.Speech.Synthesis.VoiceGender]::NotSet, [System.Speech.Synthesis.VoiceAge]::NotSet, 0, [Globalization.CultureInfo]::GetCultureInfo('pt-BR')) } catch {} }
      $s.Rate = [int]$req.rate
      $s.SetOutputToWaveFile([string]$req.out)
      $s.Speak([string]$req.text)
      $s.SetOutputToNull()
      [Console]::Out.WriteLine((ConvertTo-Json -InputObject @{ ok = $true } -Compress))
    }
  } catch {
    try { $s.SetOutputToNull() } catch {}
    [Console]::Out.WriteLine((ConvertTo-Json -InputObject @{ ok = $false; error = $_.Exception.Message } -Compress))
  }
}
"""


class TtsError(Exception):
    pass


class WindowsTts:
    """Gera WAV com as vozes instaladas no Windows. Em outro sistema, `available` é False."""

    TIMEOUT = 20.0

    def __init__(self, runner=None):
        self._runner = runner            # testes injetam um processo falso
        self._proc = None
        self._out: queue.Queue = queue.Queue()
        self._lock = threading.Lock()
        self._voices: list[dict] | None = None
        self._cache: OrderedDict[str, bytes] = OrderedDict()

    @property
    def available(self) -> bool:
        return self._runner is not None or sys.platform == "win32"

    def _start(self):
        if self._proc is not None and self._proc.poll() is None:
            return
        if self._runner is not None:
            self._proc = self._runner()
        else:
            encoded = base64.b64encode(_WORKER.encode("utf-16-le")).decode()
            self._proc = subprocess.Popen(
                ["powershell", "-NoProfile", "-NonInteractive", "-EncodedCommand", encoded],
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                text=True, encoding="utf-8", bufsize=1,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        self._out = queue.Queue()
        proc = self._proc
        threading.Thread(target=self._pump, args=(proc,), daemon=True, name="jarvis-tts").start()

    def _pump(self, proc):
        for line in proc.stdout:
            line = line.strip()
            if line.startswith("{"):
                self._out.put(line)
        self._out.put(None)

    def _ask(self, req: dict) -> dict:
        if not self.available:
            raise TtsError("As vozes do PC só existem no Windows.")
        with self._lock:
            self._start()
            try:
                self._proc.stdin.write(json.dumps(req, ensure_ascii=False) + "\n")
                self._proc.stdin.flush()
                line = self._out.get(timeout=self.TIMEOUT)
            except (OSError, queue.Empty) as exc:
                self._kill()
                raise TtsError("A voz do PC não respondeu.") from exc
            if line is None:
                self._kill()
                raise TtsError("A voz do PC fechou inesperadamente.")
        data = json.loads(line)
        if not data.get("ok"):
            raise TtsError(f"A voz do PC falhou: {str(data.get('error', ''))[:200]}")
        return data

    def _kill(self):
        if self._proc is not None:
            try:
                self._proc.kill()
            except Exception:  # noqa: BLE001
                pass
        self._proc = None

    def voices(self, refresh: bool = False) -> list[dict]:
        if self._voices is None or refresh:
            raw = self._ask({"op": "voices"}).get("voices") or []
            if isinstance(raw, dict):
                raw = [raw]
            self._voices = [{"name": str(v.get("name", ""))[:80], "lang": str(v.get("lang", ""))[:16],
                             "gender": str(v.get("gender", ""))[:16]} for v in raw if v.get("name")]
        return self._voices

    def synth(self, text: str, voice: str = "", rate: int = 0) -> bytes:
        text = " ".join(str(text).split())[:400]
        if not text:
            raise TtsError("Nada para falar.")
        if voice and voice not in {v["name"] for v in self.voices()}:
            voice = ""  # voz removida do Windows: volta para a automática
        rate = max(-10, min(10, int(rate)))
        key = hashlib.sha256(f"{voice}|{rate}|{text}".encode()).hexdigest()
        if key in self._cache:
            self._cache.move_to_end(key)
            return self._cache[key]
        fd, path = tempfile.mkstemp(prefix="sexta-voz-", suffix=".wav")
        os.close(fd)
        try:
            self._ask({"op": "say", "text": text, "voice": voice, "rate": rate, "out": path})
            audio = Path(path).read_bytes()
        finally:
            Path(path).unlink(missing_ok=True)
        if len(audio) < 100:
            raise TtsError("A voz do PC não gerou áudio.")
        self._cache[key] = audio
        while len(self._cache) > 40:
            self._cache.popitem(last=False)
        return audio

    def close(self):
        with self._lock:
            self._kill()
