"""Voz: palavra de ativação, cancelamento, ouvinte com áudio/reconhecedor simulados e download do modelo.

O microfone real e o Vosk NÃO foram exercitados (não existem neste ambiente); aqui só a lógica ao redor deles.
"""
import io
import json
import threading
import zipfile

import sys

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


def test_build_listener_guides_the_user(tmp_path, monkeypatch):
    monkeypatch.setitem(sys.modules, "vosk", None)   # simula o pacote de voz ausente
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


# ------------------------------------------------------------------ só a voz do dono
class FakeRec:
    """Reconhecedor que devolve frases prontas (texto + vetor do locutor)."""

    def __init__(self, results):
        self.results = list(results)

    def AcceptWaveform(self, data):
        return True

    def Result(self):
        text, spk = self.results.pop(0)
        return json.dumps({"text": text, **({"spk": spk} if spk else {})})

    def PartialResult(self):
        return "{}"


def _run(results, verifier=None, enroll=None):
    events, done = [], threading.Event()
    n = len(results)

    class Src:
        def __enter__(self): return self
        def __exit__(self, *a): pass
        def read(self):
            if not rec.results:
                done.set(); lst._stop.set(); return b""
            return b"x"
    rec = FakeRec(results)
    lst = voice.VoiceListener(Src, rec, lambda k, t: events.append((k, t)), verifier=verifier)
    if enroll is not None:
        lst.start_enrollment(enroll)
    lst.start(); done.wait(3); lst.stop()
    return [e for e in events if e[0] not in ("heard", "stopped")]


def test_other_people_saying_sexta_feira_are_ignored():
    owner, other = [1.0, 0.0, 0.2], [0.0, 1.0, 0.1]
    verifier = lambda spk: bool(spk) and voice.cosine(spk, owner) >= 0.5
    ev = _run([("sexta feira abra o paint", other), ("sexta feira abra o paint", [0.9, 0.1, 0.25]),
               ("sexta feira", None)], verifier)
    assert ev == [("not_owner", "sexta feira abra o paint"), ("command", "abra o paint"),
                  ("not_owner", "sexta feira")]


def test_enrollment_collects_five_wake_phrases():
    got = []
    vec = [0.5, 0.5, 0.1]
    results = [("bom dia", vec)] + [("sexta feira abra o bloco de notas", vec)] * 5
    ev = _run(results, enroll=got.append)
    assert len(got) == 1 and len(got[0]) == 5
    assert ev[-1] == ("enroll", "done") and ev[0][0] == "enroll"
    assert "Sexta-Feira" in ev[0][1].split("|")[1]


def test_flat_portuguese_model_is_recognized(tmp_path):
    d = tmp_path / "vosk-model-small-pt-0.3"
    d.mkdir()
    (d / "final.mdl").write_bytes(b"x")
    assert voice.find_model(tmp_path) == d          # o modelo pt 0.3 não tem am/ nem conf/
    s = tmp_path.parent / "spk" / "vosk-model-spk-0.4"
    s.mkdir(parents=True)
    (s / "final.ext.raw").write_bytes(b"x"); (s / "mean.vec").write_bytes(b"x")
    assert voice.find_spk_model(tmp_path) == s


def test_bridge_verifies_against_the_recorded_voice():
    from jarvis_windows.voice_bridge import VoiceBridge

    class C:
        def __init__(self): self.check, self.posts = {}, []
        def _call(self, m, path, body=None):
            if m == "GET": return {"check": self.check}
            self.posts.append((path, body)); return {}
    c = C()
    t = [0.0]
    b = VoiceBridge(c, None, clock=lambda: t[0])
    assert b.verify(None) is True                     # desligado: qualquer voz
    c.check = {"only_my_voice": True, "print": [1, 0, 0], "threshold": 0.5}
    assert b.verify([0, 1, 0]) is True                # ainda no cache antigo (20 s)
    t[0] = 30
    assert b.verify([0, 1, 0]) is False and b.verify([0.9, 0.2, 0]) is True and b.verify(None) is False
    b._enrolled([[1, 2, 3]] * 5)
    assert c.posts[-1][0] == "/api/settings/voiceprint"


# ------------------------------------------------------------------ duas palmas
import array as _array
import math as _math
import random as _random


def _audio(events, seconds=3.0, noise=150):
    """events: lista de (tempo_s, tipo) com tipo 'palma' | 'fala' | 'porta'."""
    rnd = _random.Random(7)
    n = int(16000 * seconds)
    buf = [rnd.gauss(0, noise) for _ in range(n)]
    for t, kind in events:
        start = int(t * 16000)
        if kind == "palma":       # estalo: ~40 ms, decai rápido
            for i in range(int(0.04 * 16000)):
                if start + i < n:
                    buf[start + i] += rnd.gauss(0, 14000) * _math.exp(-i / 160)
        elif kind == "fala":      # som que cresce devagar e dura 400 ms
            for i in range(int(0.4 * 16000)):
                if start + i < n:
                    env = min(1.0, i / 1600) * 9000
                    buf[start + i] += env * _math.sin(2 * _math.pi * 180 * i / 16000)
        elif kind == "porta":     # pancada com reverberação longa
            for i in range(int(0.35 * 16000)):
                if start + i < n:
                    buf[start + i] += rnd.gauss(0, 15000) * _math.exp(-i / 2400)
    pcm = _array.array("h", [max(-32768, min(32767, int(x))) for x in buf]).tobytes()
    return [pcm[i:i + 8000] for i in range(0, len(pcm), 8000)]   # blocos de 0,25 s como o microfone


def _claps(events, **kw):
    det = voice.ClapDetector()
    return sum(det.feed(chunk) for chunk in _audio(events, **kw))


def test_two_claps_wake_her_up():
    assert _claps([(0.5, "palma"), (0.9, "palma")]) == 1
    assert _claps([(0.5, "palma"), (1.2, "palma")]) == 1


def test_things_that_are_not_two_claps():
    assert _claps([(0.5, "palma")]) == 0                                    # uma palma
    assert _claps([(0.5, "palma"), (2.2, "palma")]) == 0                    # longe demais
    assert _claps([(0.3, "fala"), (0.9, "fala"), (1.5, "fala")]) == 0       # alguém falando alto
    assert _claps([(0.5, "porta"), (1.0, "porta")]) == 0                    # porta batendo
    assert _claps([(0.3, "palma"), (0.6, "palma"), (0.9, "palma"), (1.2, "palma"), (1.5, "palma")]) == 0  # aplauso


def test_clap_arms_the_listener_for_the_next_sentence():
    chunks = _audio([(0.3, "palma"), (0.7, "palma")], seconds=1.5)
    events, done = [], threading.Event()

    class Src:
        def __enter__(self): return self
        def __exit__(self, *a): pass
        def read(self):
            if chunks:
                return chunks.pop(0)
            done.set(); lst._stop.set(); return b""

    class Rec:
        said = False
        def AcceptWaveform(self, d): return True
        def Result(self):
            if not chunks and not Rec.said:
                Rec.said = True
                return json.dumps({"text": "abra a calculadora"})
            return json.dumps({"text": ""})
        def PartialResult(self): return "{}"
    lst = voice.VoiceListener(Src, Rec(), lambda k, t: events.append((k, t)))
    lst.start(); done.wait(5); lst.stop()
    kinds = [k for k, _ in events]
    assert "clap" in kinds and ("command", "abra a calculadora") in events


def test_bridge_answers_claps_and_commands_out_loud():
    from jarvis_windows.voice_bridge import VoiceBridge

    class C:
        base, token = "http://127.0.0.1:9", "x"
        def __init__(self): self.posts = []
        def _call(self, m, path, body=None):
            if m == "GET": return {"check": {}, "call_name": "Everton"}
            self.posts.append((path, body)); return {}
        def submit(self, text): return {"status": "pending_confirmation"}
    said = []
    b = VoiceBridge(C(), None)
    b.say = said.append
    b._event("clap", "")
    assert said[-1].endswith("Everton.") or said[-1].endswith("Everton?")
    assert b.client.posts[-1] == ("/api/voice/event", {"kind": "armed", "text": ""})
    b._event("command", "desligue o computador")
    assert said[-1] == "Preciso da sua confirmação na tela, Everton."
