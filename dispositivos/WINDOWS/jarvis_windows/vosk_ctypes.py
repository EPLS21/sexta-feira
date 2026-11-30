"""Vosk sem cffi: liga direto na biblioteca libvosk (DLL do pacote vosk) com ctypes.

O pacote oficial `vosk` depende do `cffi`, que ainda não tem versão pronta para Pythons muito novos
(ex.: 3.15). As DLLs do vosk funcionam em qualquer Python 64 bits; aqui só reproduzimos a pequena parte
da API usada pela Sexta-Feira: Model, SpkModel, KaldiRecognizer e SetLogLevel.
"""
from __future__ import annotations

import ctypes
import os
import sys
from importlib.util import find_spec
from pathlib import Path

_lib = None


def _vosk_dir() -> Path:
    spec = find_spec("vosk")
    if spec is None or not spec.submodule_search_locations:
        raise ImportError("pacote vosk não instalado")
    return Path(list(spec.submodule_search_locations)[0])


def _load():
    global _lib
    if _lib is not None:
        return _lib
    folder = _vosk_dir()
    if sys.platform == "win32":
        os.add_dll_directory(str(folder))   # libstdc++ e libgcc ao lado da libvosk.dll
        lib = ctypes.CDLL(str(folder / "libvosk.dll"))
    else:
        lib = ctypes.CDLL(str(folder / "libvosk.so"))
    p, c, i, f = ctypes.c_void_p, ctypes.c_char_p, ctypes.c_int, ctypes.c_float
    sig = {
        "vosk_set_log_level": (None, [i]),
        "vosk_model_new": (p, [c]), "vosk_model_free": (None, [p]),
        "vosk_spk_model_new": (p, [c]), "vosk_spk_model_free": (None, [p]),
        "vosk_recognizer_new": (p, [p, f]), "vosk_recognizer_new_spk": (p, [p, f, p]),
        "vosk_recognizer_free": (None, [p]),
        "vosk_recognizer_accept_waveform": (i, [p, c, i]),
        "vosk_recognizer_result": (c, [p]), "vosk_recognizer_partial_result": (c, [p]),
        "vosk_recognizer_final_result": (c, [p]),
    }
    for name, (res, args) in sig.items():
        fn = getattr(lib, name)
        fn.restype, fn.argtypes = res, args
    _lib = lib
    return lib


def SetLogLevel(level: int) -> None:  # noqa: N802 - mesmo nome da API oficial
    _load().vosk_set_log_level(level)


class Model:
    def __init__(self, path: str):
        self._h = _load().vosk_model_new(str(path).encode("utf-8"))
        if not self._h:
            raise Exception("Failed to create a model")

    def __del__(self):
        if getattr(self, "_h", None):
            _load().vosk_model_free(self._h)


class SpkModel:
    def __init__(self, path: str):
        self._h = _load().vosk_spk_model_new(str(path).encode("utf-8"))
        if not self._h:
            raise Exception("Failed to create a speaker model")

    def __del__(self):
        if getattr(self, "_h", None):
            _load().vosk_spk_model_free(self._h)


class KaldiRecognizer:
    def __init__(self, model: Model, rate: float, spk: SpkModel | None = None):
        lib = _load()
        self._model, self._spk = model, spk   # mantém vivos enquanto o reconhecedor existir
        self._h = (lib.vosk_recognizer_new_spk(model._h, float(rate), spk._h) if spk
                   else lib.vosk_recognizer_new(model._h, float(rate)))
        if not self._h:
            raise Exception("Failed to create a recognizer")

    def AcceptWaveform(self, data: bytes) -> bool:  # noqa: N802
        res = _load().vosk_recognizer_accept_waveform(self._h, bytes(data), len(data))
        if res < 0:
            raise Exception("Failed to process waveform")
        return res != 0

    def Result(self) -> str:  # noqa: N802
        return _load().vosk_recognizer_result(self._h).decode("utf-8")

    def PartialResult(self) -> str:  # noqa: N802
        return _load().vosk_recognizer_partial_result(self._h).decode("utf-8")

    def FinalResult(self) -> str:  # noqa: N802
        return _load().vosk_recognizer_final_result(self._h).decode("utf-8")

    def __del__(self):
        if getattr(self, "_h", None):
            _load().vosk_recognizer_free(self._h)
