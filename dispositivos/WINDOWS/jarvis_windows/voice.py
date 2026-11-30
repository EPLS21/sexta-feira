"""Voz no PC: reconhecimento offline em português (Vosk) com a palavra de ativação "Sexta-Feira".

  python WINDOWS\\jarvis_windows\\voice.py download     (baixa o modelo de voz pequeno, ~30 MB)

Camadas:
  * WakeGate: decide, a partir do texto reconhecido, se é um comando (testado sem microfone);
  * VoiceListener: lê o áudio e alimenta o WakeGate em uma thread (microfone e Vosk entram por injeção);
  * ensure_model / find_model: baixam e localizam o modelo de voz.
O microfone só abre quando o usuário liga o botão. A voz NUNCA confirma ações sensíveis: isso exige clique.
"""
from __future__ import annotations

import json
import re
import shutil
import sys
import threading
import time
import urllib.request
import zipfile
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
for _p in (ROOT, ROOT / "NETWORK"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

from jarvis_protocol import fold  # noqa: E402

MODEL_NAME = "vosk-model-small-pt-0.3"
MODEL_URLS = (f"https://alphacephei.com/vosk/models/{MODEL_NAME}.zip",
              f"https://huggingface.co/rhasspy/vosk-models/resolve/main/pt/{MODEL_NAME}.zip")
SAMPLE_RATE = 16000
# "Sexta-Feira" chega do reconhecedor como "sexta feira", "sexta-feira" ou "sextafeira"; "sexta" sozinha não ativa.
WAKE_WORDS = {"sextafeira", "jarvis", "jarvi", "jarves", "jarbis", "jarviz", "djarvis", "gervis", "jarvs"}
WAKE_PAIRS = {("sexta", "feira"), ("sexta", "fera"), ("sexto", "feira")}
CANCEL_WORDS = {"cancela", "cancelar", "cancele", "esquece", "esqueca", "deixa", "para"}


class VoiceError(Exception):
    """Falha mostrada ao usuário (texto em português)."""


@dataclass
class GateResult:
    kind: str                # "command" | "armed" | "cancelled"
    command: str = ""


class WakeGate:
    """Só "Sexta-Feira, <pedido>" vira comando. Dizer só "Sexta-Feira" arma a escuta do próximo trecho por alguns segundos."""

    def __init__(self, arm_seconds: float = 8.0, wake_words=WAKE_WORDS):
        self.arm_seconds, self.wake_words = arm_seconds, set(wake_words)
        self._armed_until = 0.0

    def arm(self, now: float) -> None:
        self._armed_until = now + self.arm_seconds

    def is_armed(self, now: float) -> bool:
        return now < self._armed_until

    def feed(self, text: str, now: float) -> GateResult | None:
        # palavra original (com acentos) e forma comparável (sem acento nem pontuação), sempre alinhadas
        pairs = [(tok, re.sub(r"[^a-z0-9]", "", fold(tok))) for tok in text.split()]
        pairs = [(tok, key) for tok, key in pairs if key]
        if not pairs:
            return None
        armed = self.is_armed(now)
        wake_end = None
        for i, (_, key) in enumerate(pairs):
            if key in self.wake_words:
                wake_end = i + 1
                break
            if i + 1 < len(pairs) and (key, pairs[i + 1][1]) in WAKE_PAIRS:
                wake_end = i + 2
                break
        if wake_end is None and not armed:
            return None  # conversa comum perto do microfone: ignorada
        rest = pairs[wake_end:] if wake_end is not None else pairs
        if rest and rest[0][1] in CANCEL_WORDS and len(rest) <= 2:
            self._armed_until = 0.0
            return GateResult("cancelled")
        if not rest:
            self.arm(now)
            return GateResult("armed")
        self._armed_until = 0.0
        return GateResult("command", " ".join(tok for tok, _ in rest).strip(" ,.;:!?"))


class VoiceListener:
    """Lê áudio, reconhece e entrega eventos: partial, heard, command, armed, cancelled, error, stopped."""

    def __init__(self, source_factory, recognizer, on_event, gate: WakeGate | None = None, clock=time.monotonic):
        self.source_factory, self.recognizer, self.on_event = source_factory, recognizer, on_event
        self.gate, self.clock = gate or WakeGate(), clock
        self._stop = threading.Event()
        self.thread = threading.Thread(target=self._run, name="jarvis-voice", daemon=True)

    def start(self) -> None:
        self.thread.start()

    def stop(self, timeout: float = 3.0) -> None:
        self._stop.set()
        self.thread.join(timeout)

    def _run(self) -> None:
        try:
            with self.source_factory() as source:
                while not self._stop.is_set():
                    data = source.read()
                    if not data:
                        continue
                    if self.recognizer.AcceptWaveform(data):
                        text = (json.loads(self.recognizer.Result()).get("text") or "").strip()
                        if text:
                            self.on_event("heard", text)
                            res = self.gate.feed(text, self.clock())
                            if res:
                                self.on_event(res.kind, res.command)
                    else:
                        partial = (json.loads(self.recognizer.PartialResult()).get("partial") or "").strip()
                        if partial:
                            self.on_event("partial", partial)
        except VoiceError as exc:
            self.on_event("error", str(exc))
        except Exception as exc:  # noqa: BLE001 - microfone ausente, bloqueado, etc.
            self.on_event("error", f"O microfone não pôde ser usado: {exc}")
        finally:
            self.on_event("stopped", "")


class SoundDeviceSource:
    """Microfone padrão do Windows via sounddevice (16 kHz, mono, 16 bits)."""

    def __init__(self, device=None):
        try:
            import sounddevice
        except ImportError:
            raise VoiceError("O pacote de voz não está instalado. Rode instalar_voz.bat.") from None
        self._stream = sounddevice.RawInputStream(samplerate=SAMPLE_RATE, blocksize=4000, dtype="int16",
                                                  channels=1, device=device)

    def __enter__(self):
        self._stream.start()
        return self

    def __exit__(self, *exc):
        self._stream.stop()
        self._stream.close()

    def read(self) -> bytes:
        data, _overflow = self._stream.read(4000)
        return bytes(data)


def find_model(base: Path) -> Path | None:
    """A pasta do modelo é a que contém «am» e «conf» (o zip extrai uma subpasta)."""
    base = Path(base)
    for candidate in [base, *sorted(p for p in base.glob("*") if p.is_dir())]:
        if (candidate / "am").is_dir() and (candidate / "conf").is_dir():
            return candidate
    return None


def ensure_model(base: Path, urls=MODEL_URLS, opener=urllib.request.urlopen, progress=print) -> Path:
    base = Path(base)
    found = find_model(base)
    if found:
        return found
    base.mkdir(parents=True, exist_ok=True)
    archive = base / "modelo.zip"
    last = None
    for url in urls:
        try:
            progress(f"Baixando o modelo de voz: {url}")
            with opener(url, timeout=60) as resp, open(archive, "wb") as out:
                shutil.copyfileobj(resp, out)
            with zipfile.ZipFile(archive) as z:
                for name in z.namelist():  # protege contra caminhos fora da pasta
                    if Path(name).is_absolute() or ".." in Path(name).parts:
                        raise VoiceError("O arquivo do modelo tem caminhos inválidos.")
                z.extractall(base)
            archive.unlink(missing_ok=True)
            found = find_model(base)
            if found:
                return found
            last = "O arquivo baixado não parece um modelo de voz."
        except (OSError, zipfile.BadZipFile, VoiceError) as exc:
            last = str(exc)  # tenta o próximo endereço
    archive.unlink(missing_ok=True)
    raise VoiceError(f"Não consegui baixar o modelo de voz ({last}). Verifique a internet e tente de novo.")


def build_listener(model_base: Path, on_event, device=None) -> VoiceListener:
    """Monta o ouvinte real (Vosk + microfone). Erros viram VoiceError com instrução."""
    model_dir = find_model(model_base)
    if model_dir is None:
        raise VoiceError("O modelo de voz ainda não foi baixado. Rode instalar_voz.bat.")
    try:
        import vosk
    except ImportError:
        raise VoiceError("O pacote de voz não está instalado. Rode instalar_voz.bat.") from None
    vosk.SetLogLevel(-1)
    recognizer = vosk.KaldiRecognizer(vosk.Model(str(model_dir)), SAMPLE_RATE)
    return VoiceListener(lambda: SoundDeviceSource(device), recognizer, on_event)


if __name__ == "__main__":
    if sys.argv[1:] == ["download"]:
        try:
            print("Modelo pronto em:", ensure_model(ROOT / "VOICE" / "model"))
        except VoiceError as exc:
            print(exc)
            sys.exit(1)
    else:
        print("Uso: python voice.py download")
