"""Simulador de celular, laço de conexão compartilhado e arquivos de configuração de exemplo."""
import asyncio
import json
import sys
import types
from pathlib import Path

import pytest

from jarvis_core.config import Settings
from jarvis_phone_sim.__main__ import do_pair, slug
from jarvis_phone_sim.phone import PhoneSimulator
from jarvis_protocol import command_sig_fields
from jarvis_protocol import client as net
from jarvis_security import sign, signing_key_from_token
from jarvis_windows.agent import AgentConfig

from conftest import ROOT, Clock, device_ws, drain

TOKEN = "token-do-celular-simulado"


def signed(action, params, cid="p1", device="poco-f7", token=TOKEN, issued=1_700_000_000.0, ttl=300.0):
    expires = issued + ttl
    sig = sign(signing_key_from_token(token), command_sig_fields(cid, device, action, params, issued, expires))
    return {"type": "command", "id": cid, "action": action, "params": params,
            "issued_at": issued, "expires_at": expires, "sig": sig}


@pytest.fixture
def phone():
    return PhoneSimulator("poco-f7", TOKEN, clock=Clock(1_700_000_000.0))


def result_of(replies):
    return [r for r in replies if r["type"] == "result"][-1]


# ------------------------------------------------------------------------ simulador
def test_simulator_marks_every_result_as_simulated(phone):
    replies = phone.handle_message(signed("notify", {"text": "reunião às 15h"}))
    assert [r["type"] for r in replies] == ["ack", "result"]
    res = result_of(replies)
    assert res["ok"] and res["detail"].startswith("SIMULADO") and "Nada foi feito" in res["detail"]
    assert phone.log == ["Notificar: reunião às 15h"]


def test_simulator_refuses_what_a_real_client_would_refuse(phone):
    bad_sig = signed("notify", {"text": "x"}, cid="a")
    bad_sig["sig"] = "0" * 64
    assert result_of(phone.handle_message(bad_sig))["ok"] is False
    assert result_of(phone.handle_message(signed("notify", {"text": "x"}, cid="b", token="outro")))["ok"] is False
    assert result_of(phone.handle_message(signed("notify", {"text": "x"}, cid="c", device="s20-fe")))["ok"] is False
    assert "não é suportada" in result_of(phone.handle_message(signed("shutdown_pc", {}, cid="d")))["detail"]
    assert "não é suportada" in result_of(phone.handle_message(signed("lock_screen", {}, cid="e")))["detail"]
    old = signed("notify", {"text": "x"}, cid="f", ttl=10)
    phone.clock.advance(10 + phone.skew_tolerance + 1)
    assert "expirado" in result_of(phone.handle_message(old))["detail"]
    assert phone.log == []


def test_simulator_replay_halt_and_resume(phone):
    msg = signed("speak", {"text": "oi"})
    first = result_of(phone.handle_message(msg))
    assert phone.handle_message(msg) == [first] and phone.log == ["Falar: oi"]
    phone.handle_message({"type": "halt"})
    assert result_of(phone.handle_message(signed("speak", {"text": "oi"}, cid="p2")))["ok"] is False
    phone.handle_message({"type": "resume"})
    assert result_of(phone.handle_message(signed("speak", {"text": "oi"}, cid="p3")))["ok"] is True


def test_do_pair_and_end_to_end_with_core(client, admin, tmp_path):
    def post(url, payload):
        r = client.post(url.replace("http://core", ""), json=payload)
        return r.status_code, r.json()

    code = client.post("/api/pairing", headers=admin).json()["code"]
    body = do_pair("http://core", code, "POCO F7", tmp_path, post=post)
    creds = json.loads((tmp_path / "sim_poco-f7.json").read_text(encoding="utf-8"))
    assert body["device_id"] == creds["device_id"] == "poco-f7" and slug("S20 FE") == "s20-fe"

    sim = PhoneSimulator(creds["device_id"], creds["token"], clock=Clock(1_700_000_000.0))
    dev = {"id": creds["device_id"], "token": creds["token"], "caps": sim.capabilities,
           "headers": {"Authorization": f"Bearer {creds['token']}"}}
    with device_ws(client, dev) as ws:
        drain(ws)
        cmd = client.post("/api/commands", headers=admin, json={"text": "avise no poco que o carro está pronto"}).json()
        assert cmd["target"] == "poco-f7" and cmd["status"] == "sent"
        for msg in drain(ws):
            for reply in sim.handle_message(msg):
                ws.send_json(reply)
        drain(ws)
    state = client.get("/api/state", headers=admin).json()
    done = next(c for c in state["commands"] if c["id"] == cmd["id"])
    assert done["status"] == "done" and done["result"]["detail"].startswith("SIMULADO")
    assert next(d for d in state["devices"] if d["id"] == "poco-f7")["kind"] == "android"


# ------------------------------------------------------ laço de conexão com websockets de mentira
class FakeSocket:
    def __init__(self, incoming):
        self.sent, self._incoming = [], list(incoming)

    async def send(self, data):
        self.sent.append(json.loads(data))

    def __aiter__(self):
        async def gen():
            for item in self._incoming:
                yield item
        return gen()


class FakeConnect:
    """Imita `websockets.connect(...)` como gerenciador de contexto assíncrono."""
    calls = []
    script = []  # um item por conexão: lista de mensagens, ou Exception a lançar

    def __init__(self, url, **kwargs):
        FakeConnect.calls.append((url, kwargs))
        self.step = FakeConnect.script[len(FakeConnect.calls) - 1]

    async def __aenter__(self):
        if isinstance(self.step, BaseException):
            raise self.step
        self.sock = FakeSocket(self.step)
        FakeConnect.sockets.append(self.sock)
        return self.sock

    async def __aexit__(self, *exc):
        return False

    sockets = []


def test_serve_forever_connects_answers_and_reconnects_with_backoff(monkeypatch, phone):
    FakeConnect.calls, FakeConnect.sockets = [], []
    cmd = json.dumps(signed("notify", {"text": "olá"}))
    FakeConnect.script = [[cmd, "isso não é json", json.dumps([1, 2])],   # 1ª: recebe comando e cai
                          OSError("rede fora"), OSError("ainda fora"), OSError("de novo"), OSError("de novo 2"),
                          OSError("de novo 3"), OSError("de novo 4"), OSError("de novo 5"),
                          asyncio.CancelledError()]                          # encerra o teste
    monkeypatch.setitem(sys.modules, "websockets", types.SimpleNamespace(connect=FakeConnect))
    delays = []

    async def fake_sleep(seconds):  # sem esperar de verdade; registra cada pausa
        delays.append(seconds)

    monkeypatch.setattr(net.asyncio, "sleep", fake_sleep)
    with pytest.raises(asyncio.CancelledError):
        asyncio.run(net.serve_forever(phone, "http://100.64.0.1:8765/", "segredo"))

    url, kwargs = FakeConnect.calls[0]
    assert url == "ws://100.64.0.1:8765/ws/device"
    assert kwargs["additional_headers"] == {"Authorization": "Bearer segredo"}
    sock = FakeConnect.sockets[0]
    assert sock.sent[0]["type"] == "hello" and sock.sent[0]["capabilities"] == phone.capabilities
    assert [m["type"] for m in sock.sent[1:]] == ["ack", "result"]     # respondeu ao comando; ignorou lixo
    assert len(FakeConnect.calls) == 9
    reconnect_delays = [d for d in delays if d != net.HEARTBEAT_SECONDS]
    assert reconnect_delays[:8] == [1.0, 2.0, 4.0, 8.0, 16.0, 30.0, 30.0, 30.0]  # cresce e para em 30 s


def test_device_ws_url_handles_https():
    assert net.device_ws_url("https://pc.tailnet.ts.net:8765/") == "wss://pc.tailnet.ts.net:8765/ws/device"


# ------------------------------------------------------------------ configuração de exemplo
def test_example_configs_parse_and_mean_what_they_say(tmp_path, project):
    cfg_dir = project / "CONFIG"
    cfg_dir.mkdir(exist_ok=True)
    (cfg_dir / "jarvis.toml").write_text((ROOT / "CONFIG" / "jarvis.example.toml").read_text(encoding="utf-8"),
                                         encoding="utf-8")
    s = Settings.load(project, admin_token="t")
    assert (s.host, s.port, s.heartbeat_timeout) == ("127.0.0.1", 8765, 45)
    assert (s.command_ttl, s.sensitive_ttl, s.confirm_ttl) == (86400, 300, 300)
    assert s.ai_enabled is True and s.ai_url == "http://127.0.0.1:8000" and s.ai_model == "qwen3:8b"
    assert s.tls_cert is None and s.tls_key is None

    agent = AgentConfig.load(ROOT / "CONFIG" / "pc_agent.example.toml")
    assert list(agent.projects) == ["default"] and "MeuProjeto" in agent.projects["default"]
    assert agent.editor == ["code"] and len(agent.search_roots) == 2 and agent.skew_tolerance == 300.0
