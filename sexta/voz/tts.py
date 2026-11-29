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
import time
import wave
from pathlib import Path

import numpy as np

from .. import events
from ..config import DATA_DIR, config

VOZES = {
    # id: (nome amigável, descrição)
    "edge:en-US-EmmaMultilingualNeural": ("Sexta-feira 🎀", "Feminina, calma e eficiente, português com leve sotaque estrangeiro"),
    "edge:en-US-AvaMultilingualNeural": ("Ava", "Feminina, jovem e animada, português com sotaque americano"),
    "edge:fr-FR-VivienneMultilingualNeural": ("Vivienne", "Feminina, elegante, português com sotaque francês"),
    "edge:pt-PT-RaquelNeural": ("Raquel", "Feminina, português de Portugal"),
    "edge:en-IE-EmilyNeural": ("Emily irlandesa", "Feminina, sotaque irlandês (para respostas em inglês)"),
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
    "sexta": {"nome": "Sexta-feira (firme e ágil)", "pitch": "-3Hz", "rate": "+4%", "robo": 0.0, "fator_tom": 0.98},
    "mordomo": {"nome": "Mordomo 🎩", "pitch": "-6Hz", "rate": "-3%", "robo": 0.0, "fator_tom": 0.94},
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
        """Fala frase por frase: enquanto uma toca, a próxima já está sendo gerada (sem pausas longas)."""
        while True:
            texto = self.fila.get()
            self.parar.clear()
            self._falando = True
            frases = _dividir_frases(_limpar(texto))
            prontas: queue.Queue = queue.Queue(maxsize=2)

            def produzir():
                for f in frases:
                    if self.parar.is_set():
                        break
                    try:
                        prontas.put(_polir(*self.sintetizar(f)))
                    except Exception as e:
                        print(f"[voz] erro ao gerar fala: {e}")
                prontas.put(None)

            threading.Thread(target=produzir, daemon=True).start()
            primeira = True
            try:
                while True:
                    audio = prontas.get()
                    if audio is None or self.parar.is_set():
                        break
                    if primeira:
                        events.set_state("falando")
                        primeira = False
                    self._tocar(audio)
                    if not self.parar.is_set():
                        self._tocar(np.zeros(int(SR_SAIDA * 0.14), np.float32), medir=False)  # respiro entre frases
            except Exception as e:
                print(f"[voz] erro ao falar: {e}")
            finally:
                self._falando = False
                events.emit("nivel_voz", nivel=0.0)
                if self.fila.empty():
                    events.set_state("repouso")

    _saida = None

    def _stream(self):
        """Uma única saída de áudio aberta o tempo todo: sem estalos nem atraso ao começar cada fala."""
        import sounddevice as sd
        if self._saida is None:
            self._saida = sd.OutputStream(samplerate=SR_SAIDA, channels=1, dtype="float32", latency="low")
            self._saida.start()
        return self._saida

    def _tocar(self, audio: np.ndarray, medir: bool = True) -> None:
        bloco = SR_SAIDA // 50  # 20 ms
        for i in range(0, len(audio), bloco):
            if self.parar.is_set():
                break
            pedaco = audio[i:i + bloco]
            if medir:
                events.emit("nivel_voz", nivel=min(1.0, float(np.sqrt(np.mean(pedaco ** 2))) * 5))
            try:
                self._stream().write(pedaco.reshape(-1, 1))
            except Exception:  # fone desconectado, etc.: reabre a saída
                try:
                    self._saida.close()
                except Exception:
                    pass
                self._saida = None

    # ----- síntese -----
    def sintetizar(self, texto: str, voz: str | None = None, estilo: str | None = None) -> tuple[np.ndarray, int]:
        voz = voz or config["voz"]
        est = ESTILOS.get(estilo or config.get("estilo_voz", "normal"), ESTILOS["normal"])
        if voz.startswith("piper:"):
            audio, sr = self._piper(texto, voz.split(":", 1)[1])
            if est["fator_tom"] != 1.0:  # piper não tem ajuste de tom: reamostra
                audio, sr = _mudar_tom(audio, sr, est["fator_tom"])
        else:
            for tentativa in range(2):  # o serviço às vezes recusa uma conexão: tenta de novo antes de trocar de voz
                try:
                    audio, sr = self._edge(texto, voz.split(":", 1)[1], est)
                    break
                except Exception as e:
                    if tentativa == 0:
                        time.sleep(0.25)
                        continue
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


SR_SAIDA = 24000


def _dividir_frases(texto: str) -> list[str]:
    """Quebra em frases curtas para começar a falar mais rápido."""
    partes = re.split(r"(?<=[.!?;])\s+", texto)
    out: list[str] = []
    for p in partes:
        p = p.strip()
        if not p:
            continue
        if out and len(out[-1]) < 25:  # junta pedacinhos muito curtos ("Pronto.", "Ok.")
            out[-1] += " " + p
        else:
            out.append(p)
    return out or [texto]


def _polir(audio: np.ndarray, sr: int) -> np.ndarray:
    """Converte para a taxa da saída, corta silêncios das pontas e suaviza início e fim (sem estalos)."""
    audio = audio.astype(np.float32)
    if sr != SR_SAIDA and len(audio) > 1:
        n = int(len(audio) * SR_SAIDA / sr)
        audio = np.interp(np.linspace(0, len(audio) - 1, n), np.arange(len(audio)), audio).astype(np.float32)
    vivo = np.where(np.abs(audio) > 0.01)[0]
    if len(vivo):
        ini = max(0, vivo[0] - int(SR_SAIDA * 0.02))
        fim = min(len(audio), vivo[-1] + int(SR_SAIDA * 0.06))
        audio = audio[ini:fim]
    f = min(len(audio) // 2, int(SR_SAIDA * 0.008))
    if f > 0:
        rampa = np.linspace(0, 1, f, dtype=np.float32)
        audio[:f] *= rampa
        audio[-f:] *= rampa[::-1]
    return audio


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
