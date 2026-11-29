"""Fala (texto para voz).

- edge:<voz>   vozes neurais grátis da Microsoft (precisa de internet). Ótima qualidade.
- piper:<voz>  vozes offline (rodam no seu PC, sem internet).

Nenhuma voz imita uma pessoa real. A "Mordomo" é uma voz masculina, britânica, calma e elegante.
"""
from __future__ import annotations

import asyncio
import io
import queue
import re
import threading
import wave
from pathlib import Path

import numpy as np

from .. import events
from ..config import DATA_DIR, config

VOZES = {
    # id: (nome amigável, descrição)
    "edge:pt-BR-AntonioNeural": ("Antônio", "Masculina, brasileira, grave e calma"),
    "edge:pt-BR-FranciscaNeural": ("Francisca", "Feminina, brasileira, clara"),
    "edge:pt-BR-ThalitaMultilingualNeural": ("Thalita", "Feminina, brasileira, jovem"),
    "edge:pt-PT-DuarteNeural": ("Duarte", "Masculina, portuguesa de Portugal, formal"),
    "edge:en-US-BrianMultilingualNeural": ("Brian multilíngue", "Masculina, calma, português com leve sotaque"),
    "edge:en-US-AndrewMultilingualNeural": ("Andrew multilíngue", "Masculina, português com sotaque americano"),
    "edge:en-GB-RyanNeural": ("Ryan britânico", "Masculina, britânica, elegante (respostas em inglês)"),
    "edge:en-GB-ThomasNeural": ("Thomas britânico", "Masculina, britânica, séria (respostas em inglês)"),
    "piper:pt_BR-faber-medium": ("Faber (offline)", "Masculina, brasileira, sem internet"),
    "piper:pt_BR-cadu-medium": ("Cadu (offline)", "Masculina, brasileira, sem internet"),
    "piper:pt_BR-jeff-medium": ("Jeff (offline)", "Masculina, brasileira, sem internet"),
    "piper:pt_BR-edresson-low": ("Edresson (offline)", "Masculina, brasileira, leve, sem internet"),
}

# Estilos aplicados por cima de qualquer voz.
ESTILOS = {
    "normal": {"nome": "Normal", "pitch": "+0Hz", "rate": "+0%", "robo": 0.0, "fator_tom": 1.0},
    "mordomo": {"nome": "Mordomo 🎩", "pitch": "-8Hz", "rate": "-8%", "robo": 0.0, "fator_tom": 0.94},
    "robo_fofo": {"nome": "Robô fofinho 🤖", "pitch": "+45Hz", "rate": "+8%", "robo": 0.35, "fator_tom": 1.35},
    "robo_classico": {"nome": "Robô clássico", "pitch": "-5Hz", "rate": "-3%", "robo": 0.7, "fator_tom": 1.0},
    "ia_futurista": {"nome": "IA futurista", "pitch": "-4Hz", "rate": "-4%", "robo": 0.12, "fator_tom": 0.97},
}

PIPER_DIR = DATA_DIR / "vozes"
PIPER_URL = "https://huggingface.co/rhasspy/piper-voices/resolve/main/{lang}/{lang_full}/{name}/{q}/{voz}.onnx"


def _limpar(texto: str) -> str:
    t = re.sub(r"[*_#`~>|]", "", texto)
    t = re.sub(r"https?://\S+", "o link", t)
    t = re.sub(r"[\U0001F300-\U0001FAFF☀-➿]", "", t)  # emojis
    return re.sub(r"\s+", " ", t).strip()


class TTS:
    def __init__(self) -> None:
        self.fila: queue.Queue[str] = queue.Queue()
        self.parar = threading.Event()
        self._piper_cache: dict[str, object] = {}
        threading.Thread(target=self._loop, daemon=True, name="tts").start()
        events.on("falar", lambda e: self.falar(e["texto"]))
        events.on("parar_fala", lambda e: self.interromper())

    @property
    def falando(self) -> bool:
        return self._falando

    _falando = False

    def falar(self, texto: str) -> None:
        events.emit("resposta", texto=texto)
        if config["voz_ativa"] and texto.strip():
            self.fila.put(texto)
        else:
            events.set_state("repouso")

    def interromper(self) -> None:
        self.parar.set()
        while not self.fila.empty():
            try:
                self.fila.get_nowait()
            except queue.Empty:
                break
        try:
            import sounddevice as sd
            sd.stop()
        except Exception:
            pass

    def _loop(self) -> None:
        while True:
            texto = self.fila.get()
            self.parar.clear()
            self._falando = True
            events.set_state("falando")
            try:
                audio, sr = self.sintetizar(_limpar(texto))
                if not self.parar.is_set():
                    self._tocar(audio, sr)
            except Exception as e:
                print(f"[voz] erro ao falar: {e}")
            finally:
                self._falando = False
                if self.fila.empty():
                    events.set_state("repouso")

    def _tocar(self, audio: np.ndarray, sr: int) -> None:
        import sounddevice as sd
        bloco = sr // 20
        with sd.OutputStream(samplerate=sr, channels=1, dtype="float32") as out:
            for i in range(0, len(audio), bloco):
                if self.parar.is_set():
                    break
                pedaco = audio[i:i + bloco]
                events.emit("nivel_voz", nivel=float(np.sqrt(np.mean(pedaco ** 2)) * 4)) if i % (bloco * 2) == 0 else None
                out.write(pedaco.reshape(-1, 1))

    # ----- síntese -----
    def sintetizar(self, texto: str, voz: str | None = None, estilo: str | None = None) -> tuple[np.ndarray, int]:
        voz = voz or config["voz"]
        est = ESTILOS.get(estilo or config.get("estilo_voz", "normal"), ESTILOS["normal"])
        if voz.startswith("piper:"):
            audio, sr = self._piper(texto, voz.split(":", 1)[1])
            if est["fator_tom"] != 1.0:  # piper não tem ajuste de tom: reamostra
                audio, sr = _mudar_tom(audio, sr, est["fator_tom"])
        else:
            try:
                audio, sr = self._edge(texto, voz.split(":", 1)[1], est)
            except Exception as e:  # sem internet: cai para a voz offline
                print(f"[voz] edge falhou ({e}); usando voz offline")
                audio, sr = self._piper(texto, "pt_BR-faber-medium")
        if est["robo"]:
            audio = _efeito_robo(audio, sr, est["robo"])
        return audio, sr

    def _edge(self, texto: str, voz: str, est: dict | None = None) -> tuple[np.ndarray, int]:
        import edge_tts
        est = est or ESTILOS["normal"]
        rate = config["velocidade_voz"] if config["velocidade_voz"] not in (None, "", "+0%") else est["rate"]

        async def gerar() -> bytes:
            com = edge_tts.Communicate(texto, voz, rate=rate, pitch=est["pitch"])
            buf = bytearray()
            async for chunk in com.stream():
                if chunk["type"] == "audio":
                    buf += chunk["data"]
            return bytes(buf)

        mp3 = asyncio.run(gerar())
        return _decodificar_mp3(mp3)

    def _piper(self, texto: str, nome: str) -> tuple[np.ndarray, int]:
        from piper import PiperVoice
        if nome not in self._piper_cache:
            modelo = baixar_voz_piper(nome)
            self._piper_cache[nome] = PiperVoice.load(str(modelo))
        v = self._piper_cache[nome]
        buf = io.BytesIO()
        with wave.open(buf, "wb") as w:
            v.synthesize_wav(texto, w)
        buf.seek(0)
        with wave.open(buf, "rb") as w:
            sr = w.getframerate()
            data = np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16).astype(np.float32) / 32768
        return data, sr


def _efeito_robo(audio: np.ndarray, sr: int, intensidade: float) -> np.ndarray:
    """Modulação em anel + leve eco metálico: soa como um robozinho."""
    t = np.arange(len(audio)) / sr
    anel = audio * np.sin(2 * np.pi * 55 * t)
    atraso = int(sr * 0.012)
    eco = np.concatenate([np.zeros(atraso, np.float32), audio[:-atraso]]) if len(audio) > atraso else audio
    out = (1 - intensidade) * audio + intensidade * (0.8 * anel + 0.35 * eco)
    pico = np.max(np.abs(out)) or 1.0
    return (out / pico * 0.9).astype(np.float32)


def _mudar_tom(audio: np.ndarray, sr: int, fator: float) -> tuple[np.ndarray, int]:
    """Muda o tom tocando a voz numa taxa diferente (simples e sem dependências)."""
    return audio.astype(np.float32), int(sr * fator)


def _decodificar_mp3(mp3: bytes) -> tuple[np.ndarray, int]:
    import av
    with av.open(io.BytesIO(mp3)) as c:
        st = c.streams.audio[0]
        resampler = av.AudioResampler(format="flt", layout="mono", rate=24000)
        partes = []
        for frame in c.decode(st):
            for f in resampler.resample(frame):
                partes.append(f.to_ndarray().reshape(-1))
        for f in resampler.resample(None):
            partes.append(f.to_ndarray().reshape(-1))
    return (np.concatenate(partes) if partes else np.zeros(1, np.float32)), 24000


def baixar_voz_piper(nome: str) -> Path:
    """Baixa um modelo de voz do Piper (uma vez só) do repositório oficial rhasspy/piper-voices."""
    import requests
    PIPER_DIR.mkdir(parents=True, exist_ok=True)
    onnx = PIPER_DIR / f"{nome}.onnx"
    if onnx.exists() and (PIPER_DIR / f"{nome}.onnx.json").exists():
        return onnx
    lang_full, name, q = nome.split("-")
    url = PIPER_URL.format(lang=lang_full.split("_")[0], lang_full=lang_full, name=name, q=q, voz=nome)
    for sufixo in (".onnx", ".onnx.json"):
        r = requests.get(url + (".json" if sufixo == ".onnx.json" else ""), timeout=120)
        r.raise_for_status()
        (PIPER_DIR / f"{nome}{sufixo}").write_bytes(r.content)
    return onnx
