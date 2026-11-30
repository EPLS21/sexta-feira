"""Voz: palavra de ativação, cancelamento, ouvinte com áudio/reconhecedor simulados e download do modelo.

O microfone real e o Vosk NÃO foram exercitados (não existem neste ambiente); aqui só a lógica ao redor deles.
"""
import io
import json
import threading
import zipfile

import pytest

from jarvis_windows import voice
from jarvis_windows.voice import GateResult, VoiceError, WakeGate


def test_wake_word_with_command_in_same_phrase():
    g = WakeGate()
    assert g.feed("Jarvis, abra meu projeto no computador", 0) == GateResult("command", "abra meu projeto no computador")
    assert g.feed("jarvis abra o bloco de notas", 1) == GateResult("command", "abra o bloco de notas")


def test_ordinary_conversation_is_ignored():
    g = WakeGate()
    assert g.feed("abra meu projeto no computador", 0) is None
    assert g.feed("", 0) is None and g.feed("   ", 0) is None


def test_wake_word_alone_arms_the_next_phrase_for_a_while():
    g = WakeGate(arm_seconds=8)
    assert g.feed("jarvis", 0).kind == "armed" and g.is_armed(5)
    assert g.feed("abra a calculadora", 5) == GateResult("command", "abra a calculadora")
    assert not g.is_armed(5)  # uma vez só
    g.feed("jarvis", 10)
    assert g.feed("abra a calculadora", 20) is None  # passou do tempo


def test_cancel_disarms():
    g = WakeGate()
    g.feed("jarvis", 0)
    assert g.feed("cancela", 1).kind == "cancelled" and not g.is_armed(1)
    assert g.feed("jarvis cancelar", 2).kind == "cancelled"
    assert g.feed("jarvis cancele tudo agora", 3).kind == "command"  # não é um cancelamento curto


def test_recognizer_misspellings_of_the_name():
    g = WakeGate()
    assert g.feed("jarves abra o paint", 0) == GateResult("command", "abra o paint")


def test_push_to_talk_arm():
    g = WakeGate()
    g.arm(0)
    assert g.feed("minimize todas as janelas", 1) == GateResult("command", "minimize todas as janelas")


class FakeSource:
    def __init__(self, chunks):
        self.chunks, self.closed = list(chunks), False

    def __enter__(self): return self
    def __exit__(self, *exc): self.closed = True

    def read(self):
        return self.chunks.pop(0) if self.chunks else b""


class FakeRecognizer:
    """Cada pedaço de áudio é o próprio texto: b'final:xxx' ou b'parcial:xxx'."""

    def __init__(self): self._last = ""

    def AcceptWaveform(self, data):
        kind, _, text = data.decode().partition(":")
        self._last = text
        return kind == "final"

    def Result(self): return json.dumps({"text": self._last})
    def PartialResult(self): return json.dumps({"partial": self._last})


def _run_listener(chunks, source_factory=None):
    events, done = [], threading.Event()

    def on_event(kind, text):
        events.append((kind, text))
        if kind == "stopped":
            done.set()

    src = FakeSource(chunks)
    listener = voice.VoiceListener(source_factory or (lambda: src), FakeRecognizer(), on_event, clock=lambda: 0.0)
    listener.start()
    while src.chunks and not done.is_set():
        pass
    listener.stop()
    return events, src


def test_listener_turns_speech_into_commands():
    events, src = _run_listener([b"parcial:jarvis abra", b"final:jarvis abra o bloco de notas", b"final:bom dia pessoal"])
    kinds = [e[0] for e in events]
    assert ("partial", "jarvis abra") in events
    assert ("command", "abra o bloco de notas") in events
    assert ("heard", "bom dia pessoal") in events and kinds.count("command") == 1
    assert kinds[-1] == "stopped" and src.closed


def test_listener_reports_microphone_failure_in_portuguese():
    def broken():
        raise OSError("dispositivo ocupado")
    events, _ = _run_listener([], source_factory=broken)
    assert events[0][0] == "error" and "microfone" in events[0][1] and events[-1][0] == "stopped"


def test_listener_reports_missing_voice_package():
    def missing():
        raise VoiceError("O pacote de voz não está instalado. Rode instalar_voz.bat.")
    events, _ = _run_listener([], source_factory=missing)
    assert events[0] == ("error", "O pacote de voz não está instalado. Rode instalar_voz.bat.")


def _model_zip(with_model=True, evil=False):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        if evil:
            z.writestr("../fora.txt", "x")
        elif with_model:
            z.writestr(f"{voice.MODEL_NAME}/am/final.mdl", "x")
            z.writestr(f"{voice.MODEL_NAME}/conf/model.conf", "x")
        else:
            z.writestr("leia-me.txt", "x")
    return buf.getvalue()


def _opener(payloads):
    calls = []

    def opener(url, timeout=0):
        calls.append(url)
        data = payloads[len(calls) - 1] if isinstance(payloads, list) else payloads
        if isinstance(data, Exception):
            raise data
        return io.BytesIO(data)
    opener.calls = calls
    return opener


def test_ensure_model_downloads_extracts_and_is_idempotent(tmp_path):
    op = _opener(_model_zip())
    found = voice.ensure_model(tmp_path, opener=op, progress=lambda m: None)
    assert found == tmp_path / voice.MODEL_NAME and not (tmp_path / "modelo.zip").exists()
    voice.ensure_model(tmp_path, opener=op, progress=lambda m: None)
    assert len(op.calls) == 1  # já existia: não baixa de novo


def test_ensure_model_falls_back_to_mirror(tmp_path):
    op = _opener([OSError("sem rede"), _model_zip()])
    assert voice.ensure_model(tmp_path, opener=op, progress=lambda m: None)
    assert op.calls == list(voice.MODEL_URLS)


def test_ensure_model_failure_is_readable_and_refuses_unsafe_zip(tmp_path):
    with pytest.raises(VoiceError, match="Não consegui baixar"):
        voice.ensure_model(tmp_path, opener=_opener(OSError("sem rede")), progress=lambda m: None)
    with pytest.raises(VoiceError, match="caminhos inválidos"):
        voice.ensure_model(tmp_path / "b", opener=_opener(_model_zip(evil=True)), progress=lambda m: None)
    assert not (tmp_path / "fora.txt").exists() and not (tmp_path / "b" / "modelo.zip").exists()
    with pytest.raises(VoiceError, match="não parece um modelo"):
        voice.ensure_model(tmp_path / "c", opener=_opener(_model_zip(with_model=False)), progress=lambda m: None)


def test_build_listener_guides_the_user(tmp_path):
    with pytest.raises(VoiceError, match="modelo de voz ainda não foi baixado"):
        voice.build_listener(tmp_path, lambda *a: None)
    (tmp_path / "am").mkdir()
    (tmp_path / "conf").mkdir()
    with pytest.raises(VoiceError, match="pacote de voz não está instalado"):
        voice.build_listener(tmp_path, lambda *a: None)


def test_sexta_feira_wake_word_in_every_spelling():
    g = WakeGate()
    assert g.feed("Sexta-Feira, abra o bloco de notas", 0) == GateResult("command", "abra o bloco de notas")
    assert g.feed("sexta feira abra meu projeto no computador", 1) == GateResult("command", "abra meu projeto no computador")
    assert g.feed("sextafeira bloqueie a tela", 2) == GateResult("command", "bloqueie a tela")
    assert g.feed("sexta feira", 3).kind == "armed"
    assert g.feed("minimize todas as janelas", 4) == GateResult("command", "minimize todas as janelas")


def test_the_day_friday_alone_does_not_wake():
    g = WakeGate()
    assert g.feed("hoje é sexta e eu vou sair", 0) is None
    assert g.feed("na sexta a gente abre o projeto", 1) is None
