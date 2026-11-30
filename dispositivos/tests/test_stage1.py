"""Etapa 1 da Sexta-Feira: acesso remoto (Tailscale), QR, celular pelo navegador, voz do PC e ilha."""
import json
import socket
import threading
import time

import pytest

from conftest import device_ws, drain
from jarvis_core.app import create_app
from jarvis_core.remote import Remote
from jarvis_windows import desktop, desktop_qt
from jarvis_windows.gui import CoreClient
from jarvis_windows.voice_bridge import VoiceBridge
from jarvis_windows.voice import VoiceError

TOKEN = "test-admin-token-0123456789"


# ------------------------------------------------------------------------------ Tailscale
def _remote(responses, prober=lambda url: True, exe="tailscale"):
    calls = []

    def runner(args, timeout=0):
        calls.append(args)
        return responses[len(calls) - 1] if len(calls) <= len(responses) else (0, "")
    r = Remote(8765, finder=lambda: exe, runner=runner, prober=prober)
    r.calls = calls
    return r


RUNNING = (0, json.dumps({"BackendState": "Running", "Self": {"DNSName": "pc-everton.tail1234.ts.net."}}))


def test_remote_without_tailscale_explains_what_to_install():
    st = Remote(8765, finder=lambda: None).status()
    assert not st.installed and st.public_url == "" and "Instale o Tailscale" in st.message


def test_remote_logged_out_and_without_magicdns():
    assert "entre na sua conta" in _remote([(0, json.dumps({"BackendState": "NeedsLogin"}))]).status().message
    st = _remote([(0, json.dumps({"BackendState": "Running", "Self": {}}))]).status()
    assert st.running and "MagicDNS" in st.message and st.public_url == ""


def test_remote_running_gives_https_address_and_pairing_link():
    r = _remote([RUNNING])
    st = r.status()
    assert st.public_url == "https://pc-everton.tail1234.ts.net" and st.serving is None
    assert r.pairing_link("ABCD-2345") == "https://pc-everton.tail1234.ts.net/m/#pair=ABCD-2345"


def test_enable_runs_one_fixed_command_and_verifies_the_address():
    probed = []
    r = _remote([RUNNING, (0, "ok")], prober=lambda url: probed.append(url) or True)
    st = r.enable()
    assert len(r.calls) == 2 and r.calls[-1] == ["tailscale", "serve", "--bg", "--https=443", "http://127.0.0.1:8765"]
    assert probed == ["https://pc-everton.tail1234.ts.net/health"]
    assert st.serving is True and "verificado" in st.message


def test_enable_reports_when_the_address_does_not_answer():
    st = _remote([RUNNING, (0, "ok")], prober=lambda url: False).enable()
    assert st.serving is False and "ainda não respondeu" in st.message


def test_enable_relays_the_https_consent_link():
    out = "Serve is not enabled on your tailnet.\nTo enable, visit:\n  https://login.tailscale.com/f/serve?node=abc\n"
    st = _remote([RUNNING, (1, out)]).enable()
    assert st.serving is False and "https://login.tailscale.com/f/serve?node=abc" in st.message


def test_manual_public_url_skips_tailscale():
    r = Remote(8765, manual_url="https://meu-pc.exemplo.ts.net/", finder=lambda: pytest.fail("não deveria procurar"))
    assert r.pairing_link("X") == "https://meu-pc.exemplo.ts.net/m/#pair=X"


# ------------------------------------------------------------------------------ Core
@pytest.fixture
def remote_client(settings):
    from starlette.testclient import TestClient
    r = _remote([RUNNING] * 10)
    return TestClient(create_app(settings, remote=r))


def test_pairing_returns_link_and_scannable_qr(remote_client, admin):
    data = remote_client.post("/api/pairing", headers=admin).json()
    assert data["link"] == f"https://pc-everton.tail1234.ts.net/m/#pair={data['code']}"
    assert data["qr_svg"].startswith("<svg") and "<path" in data["qr_svg"]
    cv2 = pytest.importorskip("cv2")
    import numpy as np
    from jarvis_protocol.qr import encode
    m = encode(data["link"])
    img = np.full((len(m) + 8, len(m) + 8), 255, np.uint8)
    for r, row in enumerate(m):
        for c, v in enumerate(row):
            if v:
                img[r + 4, c + 4] = 0
    img = cv2.resize(img, (img.shape[1] * 6, img.shape[0] * 6), interpolation=cv2.INTER_NEAREST)
    assert cv2.QRCodeDetector().detectAndDecode(img)[0] == data["link"]


def test_remote_endpoints_require_admin(remote_client, admin):
    assert remote_client.get("/api/remote").status_code == 401
    assert remote_client.post("/api/remote/enable").status_code == 401
    assert remote_client.get("/api/remote", headers=admin).json()["public_url"].startswith("https://")


def test_ui_assets_are_served_with_the_right_types(remote_client):
    for path, kind in (("/app/", "text/html"), ("/app/app.js", "javascript"), ("/m/core.js", "javascript"),
                       ("/m/manifest.webmanifest", "manifest+json"), ("/app/app.css", "text/css"),
                       ("/m/sw.js", "javascript"), ("/app/island.html", "text/html")):
        r = remote_client.get(path)
        assert r.status_code == 200 and kind in r.headers["content-type"], path


def test_browser_phone_authenticates_with_subprotocol(client, fleet):
    poco = fleet["poco"]
    with client.websocket_connect("/ws/device", subprotocols=["jarvis.device.v1", "jarvis.key." + poco["token"]]) as ws:
        assert ws.receive_json()["type"] == "welcome"
    with pytest.raises(Exception):
        with client.websocket_connect("/ws/device", subprotocols=["jarvis.device.v1", "jarvis.key.errado"]) as ws:
            ws.receive_json()


def test_phone_app_receives_live_state_as_controller(client, admin, fleet):
    with client.websocket_connect("/ws/device", subprotocols=["jarvis.device.v1", "jarvis.key." + fleet["poco"]["token"]]) as ws:
        ws.receive_json()
        ws.send_json({"type": "hello", "capabilities": ["notify", "speak"], "controller": True})
        first = ws.receive_json()
        assert first["type"] == "state" and any(d["name"] == "POCO F7" and d["online"] for d in first["devices"])
        client.post("/api/commands", headers=admin, json={"text": "diga oi", "target": fleet["s20"]["id"]})
        nxt = ws.receive_json()
        assert nxt["type"] == "state" and nxt["commands"][0]["text"] == "diga oi"


def test_voice_mic_endpoint_without_voice_explains(client, admin):
    r = client.post("/api/voice/mic", headers=admin, json={"on": True})
    assert r.status_code == 501 and "programa Sexta-Feira" in r.json()["error"]


# ------------------------------------------------------------------------------ voz do PC (ponta a ponta)
class FakeListener:
    def __init__(self, on_event):
        self.on_event, self.started, self.stopped = on_event, False, False

    def start(self): self.started = True
    def stop(self, timeout=0): self.stopped = True


def test_pc_voice_end_to_end_through_a_real_core(settings):
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    base = f"http://127.0.0.1:{port}"
    made = []
    bridge = VoiceBridge(CoreClient(base, TOKEN), lambda cb, verifier=None: made.append(FakeListener(cb)) or made[-1])
    core = desktop.CoreThread(create_app(settings, voice_control=bridge.set), "127.0.0.1", port)
    core.start()
    try:
        assert desktop.wait_for_core(base, 10)
        c = CoreClient(base, TOKEN)
        assert c._call("POST", "/api/voice/mic", {"on": True})["listening"] is True and made[0].started
        made[0].on_event("partial", "sexta feira abra")
        made[0].on_event("heard", "conversa sem palavra de ativação")
        made[0].on_event("command", "abra o bloco de notas no computador")
        cmds = c.state()["commands"]
        assert cmds[0]["text"] == "abra o bloco de notas no computador"
        assert c._call("POST", "/api/voice/mic", {"on": False})["listening"] is False and made[0].stopped
    finally:
        core.stop()


def test_voice_bridge_reports_missing_voice_package():
    def broken(cb, verifier=None):
        raise VoiceError("O pacote de voz não está instalado. Rode instalar_voz.bat.")
    bridge = VoiceBridge(CoreClient("http://127.0.0.1:9", TOKEN, timeout=0.5), broken)
    r = bridge.set(True)
    assert r == {"listening": False, "message": "O pacote de voz não está instalado. Rode instalar_voz.bat."}
    assert bridge.listening is False


# ------------------------------------------------------------------------------ ilha e programa
def test_island_title_parsing_and_geometry():
    assert desktop_qt.parse_island_title("island:236x72") == (236, 72)
    for bad in ("Sexta-Feira", "island:5x5", "island:236x72; x", "", None):
        assert desktop_qt.parse_island_title(bad) is None
    assert desktop_qt.island_geometry((0, 0, 1920, 1040), 516, 106) == (702, 0, 516, 106)
    assert desktop_qt.island_geometry((1920, 0, 2560, 1400), 236, 72) == (1920 + 1162, 0, 236, 72)


def test_pc_pairs_itself_once(settings, tmp_path, monkeypatch):
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    base = f"http://127.0.0.1:{port}"
    monkeypatch.setattr(desktop, "start_agent_thread", lambda root, *a: None)
    core = desktop.CoreThread(create_app(settings), "127.0.0.1", port)
    core.start()
    try:
        assert desktop.wait_for_core(base, 10)
        assert desktop.ensure_pc_paired(base, TOKEN, tmp_path) is True
        assert desktop.ensure_pc_paired(base, TOKEN, tmp_path) is False  # já pareado: não repete
        assert [d["name"] for d in CoreClient(base, TOKEN).state()["devices"]] == ["PC"]
    finally:
        core.stop()


# ------------------------------------------------------------------------------ porta ocupada (erro real no PC do usuário)
def test_choose_port_skips_an_occupied_port():
    with socket.socket() as busy:
        busy.bind(("127.0.0.1", 0))
        busy.listen()
        taken = busy.getsockname()[1]
        assert desktop.port_free("127.0.0.1", taken)[0] is False
        port, reasons = desktop.choose_port("127.0.0.1", taken)
        assert port != taken and reasons and str(taken) in reasons[0]


def test_choose_port_gives_up_with_reason():
    with pytest.raises(OSError, match="Nenhuma porta livre"):
        desktop.choose_port("127.0.0.1", 8765, tries=3, free=lambda h, p: (False, "acesso negado"))


def test_core_thread_reports_why_it_did_not_start(settings):
    with socket.socket() as busy:
        busy.bind(("127.0.0.1", 0))
        busy.listen()
        port = busy.getsockname()[1]
        core = desktop.CoreThread(create_app(settings), "127.0.0.1", port)
        core.start()
        core.thread.join(10)
        assert not core.thread.is_alive()
        assert core.error and "SystemExit" in core.error
