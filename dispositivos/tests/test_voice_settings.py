"""Ajustes compartilhados, voz do dono (impressão de voz) e vozes do PC tocadas no celular."""
import json
import math
import queue
from pathlib import Path

import pytest

from jarvis_core.tts import TtsError, WindowsTts


class FakePowerShell:
    """Imita o processo do PowerShell: responde voices/say pelo mesmo protocolo de linhas JSON."""

    def __init__(self, voices=("Microsoft Maria Desktop", "Microsoft Daniel")):
        self.voices, self.requests, self.lines = list(voices), [], queue.Queue()
        outer = self

        class In:
            def write(self, text):
                req = json.loads(text)
                outer.requests.append(req)
                if req["op"] == "voices":
                    vs = [{"name": v, "lang": "pt-BR", "gender": "Female"} for v in outer.voices]
                    outer.lines.put(json.dumps({"ok": True, "voices": vs}))
                elif req.get("voice") == "quebrada":
                    outer.lines.put(json.dumps({"ok": False, "error": "voz quebrada"}))
                else:
                    Path(req["out"]).write_bytes(b"RIFF" + b"\0" * 200 + req["text"].encode())
                    outer.lines.put(json.dumps({"ok": True}))

            def flush(self): pass

        self.stdin = In()

    @property
    def stdout(self):
        while True:
            line = self.lines.get()
            yield line + "\n"

    def poll(self): return None
    def kill(self): pass


@pytest.fixture
def fake_ps():
    return FakePowerShell()


@pytest.fixture
def tts_client(settings, fake_ps):
    from starlette.testclient import TestClient
    from jarvis_core.app import create_app
    with TestClient(create_app(settings, tts=WindowsTts(runner=lambda: fake_ps))) as c:
        yield c


def _pair(client, admin, name, kind):
    from jarvis_protocol import actions_for_kind
    code = client.post("/api/pairing", headers=admin).json()["code"]
    r = client.post("/api/pair", json={"code": code, "name": name, "kind": kind, "capabilities": actions_for_kind(kind)})
    tok = r.json()["token"]
    return {"id": r.json()["device_id"], "headers": {"Authorization": f"Bearer {tok}"}}


def test_tts_lists_voices_and_makes_audio(fake_ps):
    t = WindowsTts(runner=lambda: fake_ps)
    assert [v["name"] for v in t.voices()] == ["Microsoft Maria Desktop", "Microsoft Daniel"]
    audio = t.synth("Olá, senhor", "Microsoft Daniel", 4)
    assert audio.startswith(b"RIFF") and b"Ol" in audio
    assert fake_ps.requests[-1]["voice"] == "Microsoft Daniel" and fake_ps.requests[-1]["rate"] == 4
    n = len(fake_ps.requests)
    assert t.synth("Olá, senhor", "Microsoft Daniel", 4) == audio and len(fake_ps.requests) == n  # cache
    t.synth("Oi", "Voz que não existe", 0)
    assert fake_ps.requests[-1]["voice"] == ""      # voz desconhecida nunca chega ao PowerShell
    with pytest.raises(TtsError):
        t.synth("   ")


def test_broken_voice_falls_back_to_the_automatic_voice(fake_ps):
    fake_ps.voices.append("quebrada")
    t = WindowsTts(runner=lambda: fake_ps)
    audio = t.synth("teste", "quebrada")
    assert audio.startswith(b"RIFF") and fake_ps.requests[-1]["voice"] == ""


def test_32_bit_only_voice_uses_the_32_bit_powershell():
    """Vozes como "IVONA 2 Ricardo OEM" só funcionam no PowerShell de 32 bits."""
    ps64, ps32 = FakePowerShell(voices=("Microsoft Maria Desktop", "quebrada")), FakePowerShell(voices=("Microsoft Maria Desktop",))
    ps32.voices.append("IVONA 2 Ricardo OEM")
    t = WindowsTts(runners=[lambda: ps64, lambda: ps32])
    assert {v["name"] for v in t.voices()} == {"Microsoft Maria Desktop", "quebrada", "IVONA 2 Ricardo OEM"}
    t.synth("Olá", "IVONA 2 Ricardo OEM")
    assert ps32.requests[-1]["voice"] == "IVONA 2 Ricardo OEM" and ps64.requests[-1]["op"] == "voices"


def test_settings_changed_on_phone_show_up_on_pc(tts_client, admin):
    c = tts_client
    poco = _pair(c, admin, "POCO F7", "android")
    st = c.get("/api/settings", headers=admin).json()
    assert st["tts"] is True and {v["name"] for v in st["voices"]} == {"Microsoft Maria Desktop", "Microsoft Daniel"}
    r = c.post("/api/settings", headers=poco["headers"], json={"voice": "Microsoft Daniel", "rate": 2, "call_name": "Everton"})
    assert r.status_code == 200, r.text
    pc = c.get("/api/state", headers=admin).json()["settings"]
    assert pc["voice"] == "Microsoft Daniel" and pc["rate"] == 2 and pc["call_name"] == "Everton"
    assert c.post("/api/settings", headers=poco["headers"], json={"voice": "Robô"}).status_code == 400
    assert c.post("/api/settings", headers=poco["headers"], json={"rate": 9}).status_code == 400
    assert c.post("/api/settings", headers=poco["headers"], json={"admin": True}).status_code == 400
    assert c.post("/api/settings", json={"rate": 1}).status_code == 401


def test_phone_plays_the_pc_voice(tts_client, admin):
    c = tts_client
    poco = _pair(c, admin, "POCO F7", "android")
    c.post("/api/settings", headers=admin, json={"voice": "Microsoft Daniel", "rate": -3})
    r = c.post("/api/tts", headers=poco["headers"], json={"text": "Pronto."})
    assert r.status_code == 200 and r.headers["content-type"] == "audio/wav" and r.content.startswith(b"RIFF")
    prev = c.post("/api/tts", headers=poco["headers"], json={"text": "Teste", "voice": "Microsoft Maria Desktop", "rate": 5})
    assert prev.status_code == 200    # ouvir antes de escolher


def test_agents_get_voice_settings(tts_client, admin):
    c = tts_client
    pc = _pair(c, admin, "PC", "windows")
    from jarvis_protocol import actions_for_kind
    with c.websocket_connect("/ws/device", headers=pc["headers"]) as ws:
        ws.receive_json()
        ws.send_json({"type": "hello", "capabilities": actions_for_kind("windows")})
        c.post("/api/settings", headers=admin, json={"voice": "Microsoft Maria Desktop", "rate": 1})
        msg = ws.receive_json()
        assert msg == {"type": "settings", "voice": "Microsoft Maria Desktop", "rate": 1}
    # ao reconectar, já recebe a voz escolhida
    with c.websocket_connect("/ws/device", headers=pc["headers"]) as ws:
        ws.receive_json()
        ws.send_json({"type": "hello", "capabilities": actions_for_kind("windows")})
        assert ws.receive_json() == {"type": "settings", "voice": "Microsoft Maria Desktop", "rate": 1}


def _vec(seed, n=128):
    return [math.sin(seed * (i + 1)) for i in range(n)]


def test_owner_voice_is_recorded_once_and_used_everywhere(tts_client, admin):
    c = tts_client
    poco = _pair(c, admin, "POCO F7", "android")
    assert c.post("/api/settings", headers=admin, json={"only_my_voice": True}).status_code == 400  # sem gravação
    bad = c.post("/api/settings/voiceprint", headers=poco["headers"], json={"vectors": [_vec(1)]})
    assert bad.status_code == 400
    ok = c.post("/api/settings/voiceprint", headers=poco["headers"], json={"vectors": [_vec(1), _vec(1.01), _vec(0.99)]})
    assert ok.status_code == 200 and ok.json()["prints"] == [{"key": poco["id"], "name": "POCO F7", "n": 3}]
    c.post("/api/settings", headers=poco["headers"], json={"only_my_voice": True, "strictness": "alto"})
    # o PC ainda não gravou: usa a gravação do celular
    chk = c.get("/api/settings", headers=admin).json()["check"]
    assert chk["only_my_voice"] and chk["threshold"] == 0.68 and len(chk["print"]) == 128
    assert abs(sum(x * x for x in chk["print"]) - 1) < 1e-3
    # o estado público não leva a impressão de voz
    assert "vec" not in json.dumps(c.get("/api/state", headers=admin).json()["settings"])
    # apagar desliga o "só a minha voz"
    c.delete("/api/settings/voiceprint", headers=admin)
    chk = c.get("/api/settings", headers=poco["headers"]).json()["check"]
    assert chk["print"] is None and chk["only_my_voice"] is False


def test_pc_voice_enroll_needs_the_program(tts_client, admin):
    assert tts_client.post("/api/voice/enroll", headers=admin).status_code == 501
