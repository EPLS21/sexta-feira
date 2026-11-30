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


class _Worker:
    """Um processo do PowerShell (64 ou 32 bits) que atende pedidos de voz em JSON."""

    TIMEOUT = 20.0

    def __init__(self, label: str, exe: str | None = None, runner=None):
        self.label, self.exe, self._runner = label, exe, runner
        self._proc = None
        self._out: queue.Queue = queue.Queue()
        self._lock = threading.Lock()

    def _start(self):
        if self._proc is not None and self._proc.poll() is None:
            return
        if self._runner is not None:
            self._proc = self._runner()
        else:
            encoded = base64.b64encode(_WORKER.encode("utf-16-le")).decode()
            self._proc = subprocess.Popen(
                [self.exe, "-NoProfile", "-NonInteractive", "-EncodedCommand", encoded],
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                text=True, encoding="utf-8", bufsize=1,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        self._out = queue.Queue()
        threading.Thread(target=self._pump, args=(self._proc, self._out), daemon=True, name="jarvis-tts").start()

    @staticmethod
    def _pump(proc, out):
        for line in proc.stdout:
            line = line.strip()
            if line.startswith("{"):
                out.put(line)
        out.put(None)

    def ask(self, req: dict) -> dict:
        with self._lock:
            try:
                self._start()
                self._proc.stdin.write(json.dumps(req, ensure_ascii=False) + "\n")
                self._proc.stdin.flush()
                line = self._out.get(timeout=self.TIMEOUT)
            except (OSError, queue.Empty) as exc:
                self.kill()
                raise TtsError("A voz do PC não respondeu.") from exc
            if line is None:
                self.kill()
                raise TtsError("A voz do PC fechou inesperadamente.")
        data = json.loads(line)
        if not data.get("ok"):
            raise TtsError(f"A voz do PC falhou: {str(data.get('error', ''))[:200]}")
        return data

    def kill(self):
        if self._proc is not None:
            try:
                self._proc.kill()
            except Exception:  # noqa: BLE001
                pass
        self._proc = None


def _windows_workers() -> list[_Worker]:
    """PowerShell 64 bits e, se existir, o de 32 bits: algumas vozes (ex.: IVONA OEM) só funcionam em 32 bits."""
    root = os.environ.get("SystemRoot", r"C:\Windows")
    out = [_Worker("64", "powershell")]
    ps32 = Path(root) / "SysWOW64" / "WindowsPowerShell" / "v1.0" / "powershell.exe"
    if ps32.is_file():
        out.append(_Worker("32", str(ps32)))
    return out


class WindowsTts:
    """Gera WAV com as vozes instaladas no Windows. Em outro sistema, `available` é False."""

    def __init__(self, runner=None, runners=None):
        if runners is not None:
            self._workers = [_Worker(str(i), runner=r) for i, r in enumerate(runners)]
        elif runner is not None:
            self._workers = [_Worker("0", runner=runner)]
        else:
            self._workers = _windows_workers() if sys.platform == "win32" else []
        self._voices: list[dict] | None = None
        self._where: dict[str, list[_Worker]] = {}
        self._broken: set[str] = set()
        self._cache: OrderedDict[str, bytes] = OrderedDict()

    @property
    def available(self) -> bool:
        return bool(self._workers)

    def voices(self, refresh: bool = False) -> list[dict]:
        if self._voices is None or refresh:
            if not self._workers:
                raise TtsError("As vozes do PC só existem no Windows.")
            seen: dict[str, dict] = {}
            where: dict[str, list[_Worker]] = {}
            errors = []
            for w in self._workers:
                try:
                    raw = w.ask({"op": "voices"}).get("voices") or []
                except TtsError as exc:
                    errors.append(exc)
                    continue
                if isinstance(raw, dict):
                    raw = [raw]
                for v in raw:
                    name = str(v.get("name", ""))[:80]
                    if not name:
                        continue
                    seen.setdefault(name, {"name": name, "lang": str(v.get("lang", ""))[:16],
                                           "gender": str(v.get("gender", ""))[:16]})
                    where.setdefault(name, []).append(w)
            if not seen and errors:
                raise errors[0]
            self._voices, self._where = list(seen.values()), where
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
        # tenta a voz escolhida em cada PowerShell que a lista; se nenhum conseguir, usa a voz automática
        attempts = [(w, voice) for w in self._where.get(voice, [])] if voice else []
        attempts += [(self._workers[0], "")] if self._workers else []
        last: TtsError | None = None
        for worker, v in attempts:
            try:
                audio = self._render(worker, text, v, rate)
            except TtsError as exc:
                last = exc
                if v:
                    log.warning("Voz «%s» falhou no PowerShell %s bits: %s", v, worker.label, exc)
                    self._broken.add(v)
                continue
            self._cache[key] = audio
            while len(self._cache) > 40:
                self._cache.popitem(last=False)
            return audio
        raise last or TtsError("Nenhuma voz do PC disponível.")

    def _render(self, worker: _Worker, text: str, voice: str, rate: int) -> bytes:
        fd, path = tempfile.mkstemp(prefix="sexta-voz-", suffix=".wav")
        os.close(fd)
        try:
            worker.ask({"op": "say", "text": text, "voice": voice, "rate": rate, "out": path})
            audio = Path(path).read_bytes()
        finally:
            Path(path).unlink(missing_ok=True)
        if len(audio) < 100:
            raise TtsError("A voz do PC não gerou áudio.")
        return audio

    def close(self):
        for w in self._workers:
            w.kill()
