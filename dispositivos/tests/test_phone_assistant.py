"""Celular como assistente: pedidos por HTTP (serviço de voz do Android) e dados para ligar o PC."""
from conftest import device_ws


def test_phone_service_asks_and_follows_its_own_command(client, fleet):
    poco = fleet["poco"]
    r = client.post("/api/device/request", headers=poco["headers"], json={"text": "abra o bloco de notas no computador"})
    body = r.json()
    assert r.status_code == 200 and body["ok"] and body["target_name"] == "PC", body["detail"]
    st = client.get(f"/api/device/commands/{body['id']}", headers=poco["headers"]).json()
    assert st["status"] in ("queued", "sent") and st["summary"]
    # outro aparelho não acompanha o pedido que não fez
    assert client.get(f"/api/device/commands/{body['id']}", headers=fleet["s20"]["headers"]).status_code == 404


def test_phone_service_sensitive_request_still_needs_the_pc(client, fleet):
    r = client.post("/api/device/request", headers=fleet["poco"]["headers"], json={"text": "desligue o computador"})
    assert r.json()["status"] == "pending_confirmation" and "confirme no PC" in r.json()["detail"]


def test_device_routes_need_a_device_token(client, admin):
    assert client.post("/api/device/request", json={"text": "oi"}).status_code == 401
    assert client.get("/api/device/wake", headers=admin).status_code == 401  # a chave do painel não serve


def test_pc_reports_its_mac_and_phones_get_wake_config(client, fleet):
    pc, poco, s20 = fleet["pc"], fleet["poco"], fleet["s20"]
    with device_ws(client, pc, hello=False) as ws:
        ws.send_json({"type": "hello", "capabilities": pc["caps"],
                      "wake_macs": ["aa-bb-cc-dd-ee-ff", "lixo", "00:00:00:00:00:00"]})
        ws.send_json({"type": "ping"})
        ws.receive_json()
    cfg = client.get("/api/device/wake", headers=poco["headers"]).json()
    assert cfg["macs"] == ["AA:BB:CC:DD:EE:FF"] and cfg["relay_url"] is None and len(cfg["key"]) == 64
    # o PC não pega a chave
    assert client.get("/api/device/wake", headers=pc["headers"]).status_code == 400
    # o S20 FE vira retransmissor, só com endereço do Tailscale
    bad = client.post("/api/device/relay", headers=s20["headers"], json={"address": "192.168.0.10", "port": 8799})
    assert bad.status_code == 400 and "Tailscale" in bad.json()["error"]
    ok = client.post("/api/device/relay", headers=s20["headers"], json={"address": "100.101.102.103", "port": 8799})
    assert ok.status_code == 200 and ok.json()["is_relay"]
    cfg = client.get("/api/device/wake", headers=poco["headers"]).json()
    assert cfg["relay_url"] == "http://100.101.102.103:8799" and cfg["relay_name"] == "S20 FE"
    assert cfg["key"] == ok.json()["key"]
    # só o próprio retransmissor se desliga
    assert client.delete("/api/device/relay", headers=poco["headers"]).json()["ok"] is False
    assert client.delete("/api/device/relay", headers=s20["headers"]).json()["ok"] is True
    assert client.get("/api/device/wake", headers=poco["headers"]).json()["relay_url"] is None


def test_removed_relay_is_not_offered(client, admin, fleet):
    s20 = fleet["s20"]
    client.post("/api/device/relay", headers=s20["headers"], json={"address": "100.64.0.9", "port": 9000})
    client.delete(f"/api/devices/{s20['id']}", headers=admin)
    assert client.get("/api/device/wake", headers=fleet["poco"]["headers"]).json()["relay_url"] is None


def test_agent_hello_carries_the_macs():
    from jarvis_windows.agent import DeviceAgent as PcAgent

    class B:
        def wake_macs(self): return ["11-22-33-44-55-66"]
    agent = PcAgent.__new__(PcAgent)
    agent.capabilities, agent._macs, agent.backend = ["notify"], None, B()
    assert agent.hello()["wake_macs"] == ["11-22-33-44-55-66"]

    class Broken:
        def wake_macs(self): raise RuntimeError("sem powershell")
    agent._macs, agent.backend = None, Broken()
    assert "wake_macs" not in agent.hello()


def test_agent_speaks_with_the_chosen_voice():
    from jarvis_windows.agent import DeviceAgent

    class B:
        def __init__(self): self.calls = []
        def speak(self, text, voice="", rate=0):
            self.calls.append((text, voice, rate)); return "fala concluída"
    agent = DeviceAgent.__new__(DeviceAgent)
    agent.backend, agent.voice, agent.rate, agent.halted = B(), "", 0, False
    agent.handle_message({"type": "settings", "voice": "Microsoft Daniel", "rate": 3})
    agent._speak("oi")
    assert agent.backend.calls[-1] == ("oi", "Microsoft Daniel", 6)
    agent.handle_message({"type": "settings", "voice": 5, "rate": 99})
    assert agent.voice == "" and agent.rate == 0
