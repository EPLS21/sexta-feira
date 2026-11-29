"""Audição: palavra de ativação ("Sexta-feira"), segurar-para-falar e transcrição.

Tudo roda no seu PC: nenhuma gravação vai para a internet.
- Vosk (modelo pequeno em português) fica atento só à palavra de ativação.
- Whisper (faster-whisper) transcreve o pedido completo, com ótima precisão.
"""
from __future__ import annotations

import collections
import json
import os
import queue
import threading
import time
import zipfile
from pathlib import Path
from typing import Callable

import numpy as np

from .. import events
from ..config import DATA_DIR, config

SR = 16000
BLOCO = 1600  # 100 ms
VOSK_URL = "https://alphacephei.com/vosk/models/vosk-model-small-pt-0.3.zip"
VOSK_DIR = DATA_DIR / "vosk-model-small-pt-0.3"


def baixar_vosk() -> Path:
    if VOSK_DIR.exists():
        return VOSK_DIR
    import requests
    print("[ouvir] baixando modelo de ativação (31 MB, uma vez só)...")
    z = DATA_DIR / "vosk.zip"
    with requests.get(VOSK_URL, stream=True, timeout=300) as r:
        r.raise_for_status()
        with open(z, "wb") as f:
            for chunk in r.iter_content(1 << 16):
                f.write(chunk)
    with zipfile.ZipFile(z) as zf:
        zf.extractall(DATA_DIR)
    z.unlink()
    return VOSK_DIR


VIRTUAIS = ("voicemod", "voicewave", "virtual", "mapeador", "mapper", "aux", "fxsound", "stereo mix",
            "mixagem estéreo", "cable output", "vb-audio", "nvidia broadcast")


def listar_microfones() -> list[str]:
    """Microfones de entrada (API MME do Windows, que aceita 16 kHz em qualquer aparelho)."""
    import sounddevice as sd
    apis = {i: a["name"] for i, a in enumerate(sd.query_hostapis())}
    nomes = []
    for d in sd.query_devices():
        if d["max_input_channels"] > 0 and (os.name != "nt" or apis[d["hostapi"]] == "MME"):
            if d["name"] not in nomes:
                nomes.append(d["name"])
    return nomes


def escolher_microfone(preferido: str = "") -> int | None:
    """Índice do microfone a usar: o escolhido nos ajustes, senão o padrão (se não for virtual),
    senão o primeiro microfone real que estiver captando som."""
    import sounddevice as sd
    apis = {i: a["name"] for i, a in enumerate(sd.query_hostapis())}
    candidatos = [(i, d["name"]) for i, d in enumerate(sd.query_devices())
                  if d["max_input_channels"] > 0 and (os.name != "nt" or apis[d["hostapi"]] == "MME")]
    if preferido:
        for i, n in candidatos:
            if preferido.lower() in n.lower():
                return i
    reais = [(i, n) for i, n in candidatos if not any(v in n.lower() for v in VIRTUAIS)]
    try:
        padrao = sd.query_devices(kind="input")["name"]
        if not any(v in padrao.lower() for v in VIRTUAIS):
            for i, n in reais:
                if padrao.startswith(n) or n.startswith(padrao[:28]):
                    return i
    except Exception:
        pass
    # testa cada microfone real por um instante e fica com o que capta mais som (os mudos dão zero)
    melhor, melhor_nivel = None, -1.0
    for i, _ in reais:
        try:
            a = sd.rec(int(0.8 * SR), samplerate=SR, channels=1, dtype="float32", device=i)
            sd.wait()
            nivel = float(np.sqrt(np.mean(a ** 2)))
        except Exception:
            continue
        if nivel > melhor_nivel:
            melhor, melhor_nivel = i, nivel
    return melhor if melhor is not None else (reais[0][0] if reais else None)


def _registrar_dlls_cuda() -> None:
    """Windows: deixa o Whisper achar as DLLs da NVIDIA instaladas via pip (nvidia-cublas-cu12, nvidia-cudnn-cu12)."""
    import os
    if os.name != "nt":
        return
    try:
        import nvidia
    except ImportError:
        return
    for base in nvidia.__path__:
        for pacote in Path(base).iterdir():
            binario = pacote / "bin"
            if binario.is_dir():
                os.add_dll_directory(str(binario))
                os.environ["PATH"] = str(binario) + os.pathsep + os.environ.get("PATH", "")


class Transcritor:
    def __init__(self) -> None:
        self.modelo = None
        self.lock = threading.Lock()

    def carregar(self):
        if self.modelo:
            return self.modelo
        _registrar_dlls_cuda()
        from faster_whisper import WhisperModel
        nome = config["whisper_modelo"] or "small"
        disp = config["whisper_dispositivo"]
        tentativas = [("cuda", "float16"), ("cpu", "int8")] if disp in ("auto", "cuda") else [("cpu", "int8")]
        for d, ct in tentativas:
            try:
                self.modelo = WhisperModel(nome, device=d, compute_type=ct)
                # teste rápido para garantir que as DLLs da GPU existem
                list(self.modelo.transcribe(np.zeros(SR, np.float32), language="pt")[0])
                print(f"[ouvir] Whisper '{nome}' carregado em {d}")
                return self.modelo
            except Exception as e:
                print(f"[ouvir] Whisper em {d} indisponível: {e}")
                self.modelo = None
        raise RuntimeError("Não consegui carregar o Whisper.")

    def transcrever(self, audio: np.ndarray) -> str:
        with self.lock:
            m = self.carregar()
            segs, _ = m.transcribe(audio, language="pt", beam_size=5, vad_filter=True,
                                   initial_prompt="Sexta-feira, dá play no Spotify. Toca uma música. Pausa. Me lembra de ligar pro cliente.")
            return " ".join(s.text.strip() for s in segs).strip()


class Ouvido:
    """Escuta o microfone continuamente e chama `ao_ouvir(texto)` com cada pedido."""

    def __init__(self, ao_ouvir: Callable[[str], None], ao_cancelar: Callable[[], None]) -> None:
        self.ao_ouvir = ao_ouvir
        self.ao_cancelar = ao_cancelar
        self.fila: queue.Queue[np.ndarray] = queue.Queue()
        self.anel: collections.deque[np.ndarray] = collections.deque(maxlen=15)  # últimos 1,5 s
        self.transcritor = Transcritor()
        self.gravando = False
        self.ptt = False
        self._buffer: list[np.ndarray] = []
        self.ativo = True

    # ----- microfone -----
    def _cb(self, indata, frames, t, status):
        self.fila.put(indata[:, 0].copy())

    def iniciar(self) -> None:
        threading.Thread(target=self._rodar, daemon=True, name="ouvido").start()
        threading.Thread(target=self._preaquecer, daemon=True).start()
        self._registrar_atalho()

    def _preaquecer(self):
        try:
            self.transcritor.carregar()
        except Exception as e:
            events.emit("erro", texto=f"Reconhecimento de voz indisponível: {e}")

    def _registrar_atalho(self) -> None:
        try:
            import keyboard
        except Exception:
            return
        atalho = config["atalho_falar"] or "ctrl+alt+space"
        ultima_tecla = atalho.split("+")[-1]
        estado = {"inicio": 0.0}

        def apertou(_=None):
            if self.ptt:
                return
            self.ptt = True
            estado["inicio"] = time.time()
            events.emit("parar_fala")
            self._comecar_gravacao(incluir_anel=False)

        def soltou(_=None):
            if not self.ptt:
                return
            self.ptt = False
            if time.time() - estado["inicio"] < 0.35:  # toque rápido = cancelar tudo
                self.gravando = False
                self._buffer = []
                self.ao_cancelar()
                return
            self._finalizar_gravacao()

        try:
            keyboard.add_hotkey(atalho, apertou, suppress=False, trigger_on_release=False)
            keyboard.on_release_key(ultima_tecla, soltou)
        except Exception as e:
            print(f"[ouvir] atalho indisponível: {e}")

    def _rodar(self) -> None:
        import sounddevice as sd
        from vosk import KaldiRecognizer, Model, SetLogLevel
        SetLogLevel(-1)
        try:
            modelo = Model(str(baixar_vosk()))
        except Exception as e:
            events.emit("erro", texto=f"Não consegui preparar a palavra de ativação: {e}")
            modelo = None
        palavras = list({w.replace("-", " ").lower() for w in config["palavra_ativacao"]} | {"sexta feira"})
        rec = KaldiRecognizer(modelo, SR, json.dumps(palavras + ["[unk]"])) if modelo else None
        stream = None
        mic_atual = None
        silencio_desde = None
        falou = False
        inicio_grav = 0.0
        piso = 0.003  # ruído de fundo estimado
        while True:
            desejado = config.get("microfone", "") or ""
            if stream is None or desejado != mic_atual:
                if stream is not None:
                    stream.close()
                mic_atual = desejado
                try:
                    disp = escolher_microfone(desejado)
                    stream = sd.InputStream(samplerate=SR, channels=1, dtype="float32", blocksize=BLOCO,
                                            callback=self._cb, device=disp)
                    stream.start()
                    nome = sd.query_devices(disp)["name"] if disp is not None else "padrão"
                    print(f"[ouvir] usando o microfone: {nome}")
                    events.emit("microfone", nome=nome)
                except Exception as e:
                    events.emit("erro", texto=f"Microfone indisponível: {e}")
                    stream = None
                    time.sleep(3)
                    continue
            try:
                bloco = self.fila.get(timeout=1)
            except queue.Empty:
                continue
            self.anel.append(bloco)
            nivel = float(np.sqrt(np.mean(bloco ** 2)))
            limiar = max(0.006, piso * 3)
            if self.gravando:
                self._buffer.append(bloco)
                events.emit("nivel_mic", nivel=min(1.0, nivel * 12)) if len(self._buffer) % 2 == 0 else None
                if self.ptt:
                    continue
                if nivel > limiar:
                    falou = True
                    silencio_desde = None
                elif silencio_desde is None:
                    silencio_desde = time.time()
                dur = time.time() - inicio_grav
                if (falou and silencio_desde and time.time() - silencio_desde > 0.9) or dur > 15 or \
                        (not falou and dur > 5):
                    self._finalizar_gravacao()
                continue
            piso = 0.98 * piso + 0.02 * min(nivel, 0.05)
            if not (rec and self.ativo and config["sempre_ouvindo"]):
                continue
            pcm = (np.clip(bloco, -1, 1) * 32767).astype(np.int16).tobytes()
            if rec.AcceptWaveform(pcm):
                txt = json.loads(rec.Result()).get("text", "")
            else:
                txt = json.loads(rec.PartialResult()).get("partial", "")
            if any(p in txt for p in palavras):
                print(f"[ouvir] palavra de ativação detectada ({txt!r})")
                rec.Reset()
                events.emit("parar_fala")
                self._comecar_gravacao(incluir_anel=True)
                # espera o pedido (até 5 s); se a pessoa já emendou a frase, o nível alto marca "falou"
                falou, silencio_desde, inicio_grav = False, None, time.time()

    def _comecar_gravacao(self, incluir_anel: bool) -> None:
        self._buffer = list(self.anel) if incluir_anel else []
        self.gravando = True
        events.set_state("ouvindo")
        _bip()

    def _finalizar_gravacao(self) -> None:
        self.gravando = False
        audio = np.concatenate(self._buffer) if self._buffer else np.zeros(0, np.float32)
        self._buffer = []
        if len(audio) < SR * 0.4:
            events.set_state("repouso")
            return
        events.set_state("pensando")
        threading.Thread(target=self._transcrever_e_enviar, args=(audio,), daemon=True).start()

    def _transcrever_e_enviar(self, audio: np.ndarray) -> None:
        try:
            texto = self.transcritor.transcrever(audio)
        except Exception as e:
            events.emit("erro", texto=str(e))
            events.set_state("repouso")
            return
        print(f"[ouvir] entendi: {texto!r}")
        if not texto or len(texto) < 2:
            events.set_state("repouso")
            return
        self.ao_ouvir(texto)


def _bip() -> None:
    try:
        import winsound
        threading.Thread(target=lambda: winsound.Beep(1046, 90), daemon=True).start()
    except Exception:
        pass
