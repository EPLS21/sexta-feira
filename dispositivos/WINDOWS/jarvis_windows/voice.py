"""Voz no PC: reconhecimento offline em português (Vosk) com a palavra de ativação "Sexta-Feira".

  python WINDOWS\\jarvis_windows\\voice.py download     (baixa o modelo de voz pequeno, ~30 MB)

Camadas:
  * WakeGate: decide, a partir do texto reconhecido, se é um comando (testado sem microfone);
  * VoiceListener: lê o áudio e alimenta o WakeGate em uma thread (microfone e Vosk entram por injeção);
  * ensure_model / find_model: baixam e localizam o modelo de voz.
O microfone só abre quando o usuário liga o botão. A voz NUNCA confirma ações sensíveis: isso exige clique.
"""
from __future__ import annotations

import array
import json
import math
import re
import shutil
import sys
import threading
import time
import logging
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
log = logging.getLogger("jarvis.voice")
SPK_NAME = "vosk-model-spk-0.4"
SPK_URLS = (f"https://alphacephei.com/vosk/models/{SPK_NAME}.zip",)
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


class ClapDetector:
    """Duas palmas seguidas (como no filme) acordam a Sexta-Feira.

    Palma = estalo curto: sobe de repente bem acima do ruído do ambiente e some em menos de ~90 ms.
    Fala, música e porta batendo têm subida mais lenta ou som mais longo. Duas palmas valem se a
    segunda vier entre 0,15 s e 0,9 s depois da primeira; uma terceira logo em seguida anula (aplauso).
    """

    WIN = 160                 # 10 ms a 16 kHz

    def __init__(self, rate: int = SAMPLE_RATE, min_level: float = 1800.0, ratio: float = 7.0):
        self.min_level, self.ratio = min_level, ratio
        self.floor = 300.0
        self.prev = 0.0
        self.t = 0                # tempo em janelas de 10 ms
        self.peak_at, self.peak = None, 0.0
        self.claps: list[int] = []
        self.cooldown_until = 0
        self.pending_at: int | None = None

    def feed(self, pcm: bytes) -> bool:
        samples = array.array("h")
        samples.frombytes(pcm[: len(pcm) - len(pcm) % 2])
        fired = False
        for i in range(0, len(samples) - self.WIN + 1, self.WIN):
            win = samples[i:i + self.WIN]
            rms = math.sqrt(sum(x * x for x in win) / self.WIN)
            fired = self._window(rms) or fired
        return fired

    def _window(self, rms: float) -> bool:
        self.t += 1
        fired = False
        if self.peak_at is not None:
            # acompanhando um possível estalo: precisa cair rápido
            if rms > self.peak:
                self.peak = rms
            elif rms < self.peak * 0.3:
                if self.t - self.peak_at <= 9:
                    fired = self._clap()
                self.peak_at = None
            elif self.t - self.peak_at > 9:
                self.peak_at = None   # som longo (fala, música): não é palma
        elif rms > max(self.min_level, self.floor * self.ratio) and self.prev < rms * 0.35:
            self.peak_at, self.peak = self.t, rms
        if self.peak_at is None and rms < self.floor * 3:
            self.floor = 0.97 * self.floor + 0.03 * max(rms, 50.0)
        self.prev = rms
        return self._tick() or fired

    def _clap(self) -> bool:
        if self.t < self.cooldown_until:
            return False
        if self.pending_at is not None:
            # 3ª palma logo depois: é aplauso ou batida, não o sinal
            self.pending_at, self.claps = None, []
            self.cooldown_until = self.t + 150
            return False
        self.claps = [c for c in self.claps if self.t - c <= 90] + [self.t]
        if len(self.claps) >= 2 and 15 <= self.claps[-1] - self.claps[-2] <= 90:
            self.pending_at = self.t     # confirma depois de ~0,35 s sem outra palma
            self.claps = []
        return False

    def _tick(self) -> bool:
        if self.pending_at is not None and self.t - self.pending_at >= 35:
            self.pending_at = None
            self.cooldown_until = self.t + 150
            return True
        return False


def cosine(a, b) -> float:
    na = sum(x * x for x in a) ** 0.5
    nb = sum(y * y for y in b) ** 0.5
    return sum(x * y for x, y in zip(a, b)) / (na * nb) if na and nb else 0.0


class Enrollment:
    """Grava a voz do dono: guarda o vetor de locutor das próximas frases com "Sexta-Feira"."""

    PHRASES = ("Sexta-Feira, abra o bloco de notas", "Sexta-Feira, que horas são",
               "Sexta-Feira, abra a calculadora", "Sexta-Feira, feche todas as janelas",
               "Sexta-Feira, abra o explorador de arquivos")

    def __init__(self, on_done, total: int = 5):
        self.on_done, self.total, self.vectors = on_done, total, []

    @property
    def prompt(self) -> str:
        return self.PHRASES[len(self.vectors) % len(self.PHRASES)]

    def offer(self, text: str, spk) -> bool:
        """True quando terminou."""
        words = [re.sub(r"[^a-z0-9]", "", fold(t)) for t in text.split()]
        has_wake = "sextafeira" in words or any((a, b) in WAKE_PAIRS for a, b in zip(words, words[1:]))
        if not has_wake or not spk:
            return False
        self.vectors.append(list(spk))
        if len(self.vectors) >= self.total:
            self.on_done(self.vectors)
            return True
        return False


class VoiceListener:
    """Lê áudio, reconhece e entrega eventos: partial, heard, command, armed, cancelled, error, stopped,
    not_owner (voz de outra pessoa) e enroll (progresso da gravação da voz do dono)."""

    def __init__(self, source_factory, recognizer, on_event, gate: WakeGate | None = None, clock=time.monotonic,
                 verifier=None):
        self.source_factory, self.recognizer, self.on_event = source_factory, recognizer, on_event
        self.gate, self.clock = gate or WakeGate(), clock
        self.verifier = verifier          # verifier(vetor_do_locutor | None) -> bool
        self.enrollment: Enrollment | None = None
        self.claps = ClapDetector()
        self.muted_until = 0.0            # enquanto a própria Sexta-Feira fala, não escuta
        self._stop = threading.Event()
        self.thread = threading.Thread(target=self._run, name="jarvis-voice", daemon=True)

    def mute(self, seconds: float) -> None:
        self.muted_until = max(self.muted_until, self.clock() + seconds)

    def start(self) -> None:
        self.thread.start()

    def stop(self, timeout: float = 3.0) -> None:
        self._stop.set()
        self.thread.join(timeout)

    def _run(self) -> None:
        try:
            with self.source_factory() as source:
                log.info("Microfone aberto (%s).", type(source).__name__)
                diag_until, diag_at, blocks, empty, peak = time.monotonic() + 30, time.monotonic(), 0, 0, 0.0
                while not self._stop.is_set():
                    data = source.read()
                    # diagnóstico nos primeiros 30 s: o microfone entrega som? (vai para LOGS/desktop.log)
                    if time.monotonic() < diag_until:
                        if not data:
                            empty += 1
                        else:
                            blocks += 1
                            samples = array.array("h")
                            samples.frombytes(data[: len(data) - len(data) % 2])
                            peak = max(peak, max((abs(x) for x in samples), default=0))
                        if time.monotonic() - diag_at >= 5:
                            log.info("Microfone: %d blocos com som, %d vazios, pico %d (de 32767).", blocks, empty, peak)
                            if blocks and peak < 50:
                                self.on_event("warn", "O microfone está mudo (só silêncio). Confira no Windows: Configurações → "
                                              "Privacidade → Microfone → permitir apps da área de trabalho, e o microfone padrão.")
                            diag_at, blocks, empty, peak = time.monotonic(), 0, 0, 0.0
                    if not data:
                        continue
                    if self.clock() < self.muted_until:
                        continue
                    if self.enrollment is None and self.claps.feed(data):
                        self.gate.arm(self.clock())
                        self.on_event("clap", "")
                        continue
                    if self.recognizer.AcceptWaveform(data):
                        result = json.loads(self.recognizer.Result())
                        text = (result.get("text") or "").strip()
                        if text:
                            log.info("Ouvi: %r (voz %s)", text, "reconhecida" if result.get("spk") else "sem vetor")
                            self.on_event("heard", text)
                            self._handle(text, result.get("spk"))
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


    def start_enrollment(self, on_done) -> str:
        self.enrollment = Enrollment(on_done)
        return self.enrollment.prompt

    def _handle(self, text: str, spk) -> None:
        enr = self.enrollment
        if enr is not None:
            before = len(enr.vectors)
            if enr.offer(text, spk):
                self.enrollment = None
                self.on_event("enroll", "done")
            elif not spk:
                self.on_event("enroll", f"{before}/{enr.total}|{enr.prompt}|Ouvi «{text}», mas o reconhecimento da voz "
                                        "(modelo de locutor) não está ativo.")
            elif len(enr.vectors) > before:
                self.on_event("enroll", f"{len(enr.vectors)}/{enr.total}|{enr.prompt}")
            else:
                self.on_event("enroll", f"{before}/{enr.total}|{enr.prompt}|Ouvi «{text}». Comece a frase com “Sexta-Feira”.")
            return
        res = self.gate.feed(text, self.clock())
        if not res:
            return
        if self.verifier is not None and not self.verifier(spk):
            self.gate._armed_until = 0.0
            self.on_event("not_owner", text)   # outra pessoa disse "Sexta-Feira": ignorado
            return
        self.on_event(res.kind, res.command)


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


class WinMMSource:
    """Microfone padrão do Windows sem pacotes extras (API waveIn do winmm, via ctypes).
    Usado quando o sounddevice não instala (ex.: Python muito novo)."""

    BLOCK = 8000          # bytes por bloco (0,25 s)
    COUNT = 6

    def __init__(self, device=None):
        if sys.platform != "win32":
            raise VoiceError("Microfone do Windows indisponível neste sistema.")
        import ctypes
        from ctypes import wintypes
        self.ct, self.wt = ctypes, wintypes

        class WAVEFORMATEX(ctypes.Structure):
            _fields_ = [("wFormatTag", wintypes.WORD), ("nChannels", wintypes.WORD),
                        ("nSamplesPerSec", wintypes.DWORD), ("nAvgBytesPerSec", wintypes.DWORD),
                        ("nBlockAlign", wintypes.WORD), ("wBitsPerSample", wintypes.WORD), ("cbSize", wintypes.WORD)]

        class WAVEHDR(ctypes.Structure):
            pass
        WAVEHDR._fields_ = [("lpData", ctypes.c_void_p), ("dwBufferLength", wintypes.DWORD),
                            ("dwBytesRecorded", wintypes.DWORD), ("dwUser", ctypes.c_size_t),
                            ("dwFlags", wintypes.DWORD), ("dwLoops", wintypes.DWORD),
                            ("lpNext", ctypes.c_void_p), ("reserved", ctypes.c_size_t)]
        self.WAVEHDR = WAVEHDR
        self.fmt = WAVEFORMATEX(1, 1, SAMPLE_RATE, SAMPLE_RATE * 2, 2, 16, 0)
        self.winmm = ctypes.windll.winmm
        self.handle = ctypes.c_void_p()
        self.device_id = 0xFFFFFFFF                     # WAVE_MAPPER = microfone padrão do Windows
        if device:
            mics = list_mics()
            if device in mics:
                self.device_id = mics.index(device)
        self.headers, self.buffers, self.next = [], [], 0

    def __enter__(self):
        ct, w = self.ct, self.winmm
        dev = self.device_id
        w.waveInOpen.argtypes = [ct.c_void_p, ct.c_uint, ct.c_void_p, ct.c_size_t, ct.c_size_t, ct.c_uint32]
        r = w.waveInOpen(ct.byref(self.handle), dev, ct.byref(self.fmt), 0, 0, 0)
        if r != 0:
            raise VoiceError(f"O Windows não liberou o microfone (código {r}). Confira se há microfone e permissão.")
        size = ct.sizeof(self.WAVEHDR)
        for _ in range(self.COUNT):
            buf = ct.create_string_buffer(self.BLOCK)
            hdr = self.WAVEHDR(ct.cast(buf, ct.c_void_p), self.BLOCK, 0, 0, 0, 0, None, 0)
            w.waveInPrepareHeader(self.handle, ct.byref(hdr), size)
            w.waveInAddBuffer(self.handle, ct.byref(hdr), size)
            self.buffers.append(buf)
            self.headers.append(hdr)
        w.waveInStart(self.handle)
        return self

    def __exit__(self, *exc):
        ct, w = self.ct, self.winmm
        w.waveInStop(self.handle)
        w.waveInReset(self.handle)
        for hdr in self.headers:
            w.waveInUnprepareHeader(self.handle, ct.byref(hdr), ct.sizeof(self.WAVEHDR))
        w.waveInClose(self.handle)

    def read(self) -> bytes:
        ct, w = self.ct, self.winmm
        hdr, buf = self.headers[self.next], self.buffers[self.next]
        deadline = time.monotonic() + 2.0
        while not hdr.dwFlags & 0x1:          # WHDR_DONE
            if time.monotonic() > deadline:
                return b""
            time.sleep(0.01)
        data = ct.string_at(buf, hdr.dwBytesRecorded)
        hdr.dwFlags &= ~0x1
        w.waveInAddBuffer(self.handle, ct.byref(hdr), ct.sizeof(self.WAVEHDR))
        self.next = (self.next + 1) % self.COUNT
        return data


def list_mics() -> list[str]:
    """Nomes dos microfones do Windows (na ordem dos índices do waveIn)."""
    if sys.platform != "win32":
        return []
    import ctypes
    from ctypes import wintypes

    class CAPS(ctypes.Structure):
        _fields_ = [("wMid", wintypes.WORD), ("wPid", wintypes.WORD), ("vDriverVersion", wintypes.UINT),
                    ("szPname", wintypes.WCHAR * 32), ("dwFormats", wintypes.DWORD), ("wChannels", wintypes.WORD),
                    ("wReserved1", wintypes.WORD)]
    w = ctypes.windll.winmm
    out = []
    for i in range(w.waveInGetNumDevs()):
        c = CAPS()
        if w.waveInGetDevCapsW(i, ctypes.byref(c), ctypes.sizeof(c)) == 0:
            out.append(c.szPname)
    return out


def _vosk():
    """O pacote oficial (com cffi) ou, se o cffi não existir para este Python, a ligação direta por ctypes."""
    try:
        import vosk
        return vosk
    except ImportError:
        try:
            from jarvis_windows import vosk_ctypes
            vosk_ctypes._load()
            return vosk_ctypes
        except (ImportError, OSError):
            raise VoiceError("O pacote de voz não está instalado. Rode instalar_voz.bat.") from None


def _mic_source(device=None):
    if device:   # microfone escolhido nos Ajustes: o waveIn acha pelo nome
        return WinMMSource(device)
    try:
        return SoundDeviceSource(None)
    except VoiceError:
        return WinMMSource(None)


def _is_model(d: Path) -> bool:
    # o modelo pequeno em português (0.3) vem "achatado" (final.mdl na raiz); os maiores usam am/ e conf/
    return (d / "final.mdl").is_file() or ((d / "am").is_dir() and (d / "conf").is_dir())


def _is_spk(d: Path) -> bool:
    return (d / "final.ext.raw").is_file() and (d / "mean.vec").is_file()


def find_model(base: Path, check=_is_model) -> Path | None:
    """A pasta do modelo (o zip extrai uma subpasta)."""
    base = Path(base)
    for candidate in [base, *sorted(p for p in base.glob("*") if p.is_dir())]:
        if check(candidate):
            return candidate
    return None


def find_spk_model(base: Path) -> Path | None:
    return find_model(Path(base).parent / "spk", _is_spk)


def ensure_model(base: Path, urls=MODEL_URLS, opener=urllib.request.urlopen, progress=print,
                 check=_is_model) -> Path:
    base = Path(base)
    found = find_model(base, check)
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
            found = find_model(base, check)
            if found:
                return found
            last = "O arquivo baixado não parece um modelo de voz."
        except (OSError, zipfile.BadZipFile, VoiceError) as exc:
            last = str(exc)  # tenta o próximo endereço
    archive.unlink(missing_ok=True)
    raise VoiceError(f"Não consegui baixar o modelo de voz ({last}). Verifique a internet e tente de novo.")


def ensure_spk_model(model_base: Path, **kw) -> Path:
    """Modelo de reconhecimento de locutor (~13 MB), para só a voz do dono ativar a Sexta-Feira."""
    return ensure_model(Path(model_base).parent / "spk", SPK_URLS, check=_is_spk, **kw)


def build_listener(model_base: Path, on_event, device=None, verifier=None) -> VoiceListener:
    """Monta o ouvinte real (Vosk + microfone). Erros viram VoiceError com instrução."""
    model_dir = find_model(model_base)
    if model_dir is None:
        raise VoiceError("O modelo de voz ainda não foi baixado. Rode instalar_voz.bat.")
    vosk = _vosk()
    vosk.SetLogLevel(-1)
    spk_dir = find_spk_model(model_base)
    if spk_dir is None:
        try:
            spk_dir = ensure_spk_model(model_base, progress=lambda m: None)
        except VoiceError:
            spk_dir = None  # sem o modelo de locutor a voz funciona, só não distingue quem fala
    model = vosk.Model(str(model_dir))
    if spk_dir is not None:
        recognizer = vosk.KaldiRecognizer(model, SAMPLE_RATE, vosk.SpkModel(str(spk_dir)))
    else:
        recognizer = vosk.KaldiRecognizer(model, SAMPLE_RATE)
    return VoiceListener(lambda: _mic_source(device), recognizer, on_event, verifier=verifier)


if __name__ == "__main__":
    if sys.argv[1:] == ["download"]:
        try:
            print("Modelo pronto em:", ensure_model(ROOT / "VOICE" / "model"))
            print("Reconhecimento da sua voz pronto em:", ensure_spk_model(ROOT / "VOICE" / "model"))
        except VoiceError as exc:
            print(exc)
            sys.exit(1)
    else:
        print("Uso: python voice.py download")
