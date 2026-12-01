"""Interface Sexta-Feira num Chromium real (Playwright): telas, QR, celular, assinatura e desempenho.

Pulado automaticamente se o Playwright/Chromium não estiver instalado (ex.: no PC do usuário).
"""
import json
import socket
import time

import pytest

pw = pytest.importorskip("playwright.sync_api")

from jarvis_core.app import create_app  # noqa: E402
from jarvis_core.remote import Remote, RemoteStatus  # noqa: E402
from jarvis_protocol import actions_for_kind, command_sig_fields  # noqa: E402
from jarvis_security import canonical_text, sign, signing_key_from_token  # noqa: E402
from jarvis_windows import desktop  # noqa: E402
from jarvis_windows.gui import CoreClient  # noqa: E402

TOKEN = "test-admin-token-0123456789"
PUBLIC = "https://pc-teste.tail0000.ts.net"


class FakeRemote(Remote):
    def status(self):
        st = RemoteStatus(installed=True, running=True, dns_name="pc-teste.tail0000.ts.net", public_url=PUBLIC,
                          serving=True, message="Acesso remoto ativo.")
        self._last = st
        return st


@pytest.fixture(scope="module")
def server(tmp_path_factory):
    import shutil
    from pathlib import Path

    from jarvis_core.config import Settings
    root = tmp_path_factory.mktemp("ui")
    shutil.copytree(Path(__file__).resolve().parents[1] / "INTERFACE", root / "INTERFACE")
    (root / "LOGS").mkdir()
    settings = Settings.load(root, admin_token=TOKEN, ai_enabled=False)
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    core = desktop.CoreThread(create_app(settings, remote=FakeRemote(port)), "127.0.0.1", port)
    core.start()
    base = f"http://127.0.0.1:{port}"
    assert desktop.wait_for_core(base, 10)
    c = CoreClient(base, TOKEN)
    import urllib.request
    devices = {}
    for name, kind in (("PC", "windows"), ("POCO F7", "android")):
        code = c.pairing()["code"]
        req = urllib.request.Request(base + "/api/pair", method="POST", headers={"Content-Type": "application/json"},
                                     data=json.dumps({"code": code, "name": name, "kind": kind,
                                                       "capabilities": actions_for_kind(kind)}).encode())
        devices[name] = json.loads(urllib.request.urlopen(req).read())
    c.submit("abra o bloco de notas no computador")
    c.submit("desligue o computador")
    yield {"base": base, "devices": devices}
    core.stop()


@pytest.fixture(scope="module")
def browser():
    with pw.sync_playwright() as p:
        try:
            b = p.chromium.launch(args=["--disable-gpu-vsync", "--disable-frame-rate-limit"])
        except Exception as exc:  # noqa: BLE001
            pytest.skip(f"Chromium indisponível: {exc}")
        yield b
        b.close()


def _page(browser, w=1440, h=900):
    page = browser.new_page(viewport={"width": w, "height": h})
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.on("console", lambda m: errors.append(m.text) if m.type == "error" and "WebSocket" not in m.text else None)
    return page, errors


def test_pc_window_shows_live_state_without_errors(server, browser):
    page, errors = _page(browser)
    page.goto(f"{server['base']}/app/#token={TOKEN}")
    page.locator("#chipCore.ok").wait_for(timeout=8000)
    assert "#token" not in page.url  # a chave sai da barra de endereço
    assert page.locator("#miniDevices li").count() == 2
    page.click(".nav[data-page='history']")
    items = page.locator("#history .item")
    assert items.count() == 2
    assert "Confirmar" in items.first.inner_text()  # desligar pede confirmação
    assert errors == []


def test_qr_on_screen_scans_to_the_pairing_link(server, browser):
    cv2 = pytest.importorskip("cv2")
    import numpy as np
    page, errors = _page(browser)
    page.goto(f"{server['base']}/app/#token={TOKEN}")
    page.click(".nav[data-page='phone']")
    page.click("#qrBtn")
    page.wait_for_selector("#qrBox svg")
    png = page.locator("#qrBox").screenshot()
    img = cv2.imdecode(np.frombuffer(png, np.uint8), cv2.IMREAD_COLOR)
    decoded = {d.detectAndDecode(img)[0] for d in (cv2.QRCodeDetector(), cv2.QRCodeDetectorAruco())}
    code = page.locator("#qrCode b").inner_text()
    assert f"{PUBLIC}/m/#pair={code}" in decoded
    assert errors == []


def test_phone_pairs_from_the_qr_link(server, browser):
    page, errors = _page(browser, 412, 915)
    code = CoreClient(server["base"], TOKEN).pairing()["code"]
    page.goto(f"{server['base']}/m/#pair={code}")
    page.fill("#pairName", "S20 FE")
    page.click("#pairBtn")
    page.wait_for_selector("#pairScreen", state="hidden", timeout=8000)
    creds = page.evaluate("JSON.parse(localStorage.getItem('sexta.device'))")
    assert creds["name"] == "S20 FE" and creds["token"]
    names = [d["name"] for d in CoreClient(server["base"], TOKEN).state()["devices"]]
    assert "S20 FE" in names
    assert errors == []


def test_phone_layout_fits_the_screen(server, browser):
    page, _ = _page(browser, 412, 915)
    page.goto(f"{server['base']}/m/")
    poco = server["devices"]["POCO F7"]
    page.evaluate(f"localStorage.setItem('sexta.device', JSON.stringify({json.dumps({'token': poco['token'], 'device_id': poco['device_id'], 'name': 'POCO F7'})}))")
    page.goto(f"{server['base']}/m/")
    page.wait_for_timeout(500)
    overflow = page.evaluate("""() => [...document.querySelectorAll('body *')].filter(el => {
        const r = el.getBoundingClientRect(); return r.width && r.right > innerWidth + 1; }).map(el => el.className)""")
    assert overflow == []


def test_phone_verifies_python_signatures_with_webcrypto(server, browser):
    """O celular confere a assinatura HMAC feita pelo Core (Python) usando WebCrypto."""
    page, errors = _page(browser, 412, 915)
    page.goto(f"{server['base']}/m/")
    token, dev = "token-de-teste-123", "poco-f7"
    now = time.time()
    fields = command_sig_fields("c1", dev, "speak", {"text": "Olá, ação concluída"}, now, now + 60)
    msg = {"type": "command", "id": "c1", "action": "speak", "params": {"text": "Olá, ação concluída"},
           "issued_at": fields["issued_at"], "expires_at": fields["expires_at"],
           "sig": sign(signing_key_from_token(token), fields), "canon": canonical_text(fields)}
    check = """async ([token, dev, msg]) => {
        const core = await import('./core.js');
        const key = await core.signingKey(token);
        const tampered = {...msg, params: {text: 'outra coisa'}};
        const badSig = {...msg, sig: msg.sig.replace(/^./, c => c === 'a' ? 'b' : 'a')};
        return [await core.verifyCommand(key, dev, msg), await core.verifyCommand(key, dev, tampered),
                await core.verifyCommand(key, dev, badSig), await core.verifyCommand(key, 'outro', msg)];
    }"""
    ok, tampered, bad_sig, other_dev = page.evaluate(check, [token, dev, msg])
    assert ok is None
    assert "não confere" in tampered and "inválida" in bad_sig and "não confere" in other_dev
    assert errors == []


def test_animation_cost_leaves_room_for_high_refresh_monitors(server, browser):
    """Sem limite de quadros: o núcleo animado precisa caber folgado em 1 quadro de 144 Hz (6,9 ms)."""
    page, _ = _page(browser)
    page.goto(f"{server['base']}/app/#token={TOKEN}")
    page.wait_for_timeout(2500)
    m = page.evaluate("({fps: window.sextaOrb.fps, ms: window.sextaOrb.frameMs})")
    assert m["ms"] < 3.0, m
    assert m["fps"] > 90, m


def test_phone_stops_fighting_when_opened_in_another_tab(server, browser):
    """O PC fecha com 4000 quando o mesmo celular conecta de novo: o app não pode reconectar sozinho (briga entre abas)."""
    page, errors = _page(browser, 412, 915)
    attempts = []
    page.route_web_socket("**/ws/device", lambda ws: attempts.append(ws))  # o "servidor" simulado
    page.goto(f"{server['base']}/m/")
    poco = server["devices"]["POCO F7"]
    page.evaluate(f"localStorage.setItem('sexta.device', JSON.stringify({json.dumps({'token': poco['token'], 'device_id': poco['device_id'], 'name': 'POCO F7'})}))")
    page.goto(f"{server['base']}/m/")
    page.wait_for_timeout(800)
    assert len(attempts) == 1
    attempts[0].close(code=4000, reason="substituída")  # o PC avisa que outra aba assumiu
    page.wait_for_timeout(5000)
    assert len(attempts) == 1  # sem novas tentativas
    assert "outra aba" in page.locator("#stateLine").inner_text()
    page.click("#stateLine")  # "usar aqui"
    page.wait_for_timeout(800)
    assert len(attempts) == 2
    assert errors == []


def test_orb_canvas_is_not_desynchronized():
    from pathlib import Path
    src = (Path(__file__).resolve().parents[1] / "INTERFACE" / "sexta_feira" / "orb.js").read_text(encoding="utf-8")
    assert "desynchronized: true" not in src


# ------------------------------------------------------------------ dentro do app Android (ponte nativa simulada)
FAKE_NATIVE = """
window.__calls = [];
window.SextaNative = {
  version: () => "2.0.0",
  scan: () => window.__calls.push(["scan"]),
  forget: () => window.__calls.push(["forget"]),
  listen: () => { window.__calls.push(["listen"]);
    setTimeout(() => window.sextaNative({type: "listen", state: "start"}), 10);
    setTimeout(() => window.sextaNative({type: "listen", state: "partial", text: "abra o bloco"}), 30);
    setTimeout(() => window.sextaNative({type: "listen", state: "final", text: "Sexta-Feira, abra o bloco de notas no computador"}), 60); },
  stopListening: () => window.__calls.push(["stop"]),
  speak: (text, id) => { window.__calls.push(["speak", text]);
    setTimeout(() => window.sextaNative({type: "speak", id, ok: true}), 10); },
  notify: (text) => { window.__calls.push(["notify", text]); return window.__notifyAnswer || "ok"; },
  canNotify: () => true,
  askNotifications: () => window.__calls.push(["askNotifications"]),
  setDevice: (json) => window.__calls.push(["setDevice", JSON.parse(json)]),
  assistant: () => JSON.stringify({wake: false, relay: true, text: "Este celular liga o PC."}),
  setWakeWord: (on) => window.__calls.push(["wake", on]),
  setRelay: (on) => window.__calls.push(["relay", on]),
  wakePc: () => window.__calls.push(["wakePc"]),
};
"""


def _native_phone(server, browser):
    page, errors = _page(browser, 412, 915)
    page.add_init_script(FAKE_NATIVE)
    sent = []

    def on_ws(ws):
        def on_message(msg):
            m = json.loads(msg)
            sent.append(m)
            if m["type"] == "request":
                ws.send(json.dumps({"type": "request_result", "rid": m["rid"], "ok": True, "status": "sent",
                                    "summary": "Abrir aplicativo «bloco de notas»", "target_name": "PC"}))
        ws.on_message(on_message)
        ws.send(json.dumps({"type": "welcome", "device_id": "poco-f7", "panic": False}))
    page.route_web_socket("**/ws/device", on_ws)
    poco = server["devices"]["POCO F7"]
    page.goto(f"{server['base']}/m/")
    page.evaluate(f"localStorage.setItem('sexta.device', JSON.stringify({json.dumps({'token': poco['token'], 'device_id': poco['device_id'], 'name': 'POCO F7'})}))")
    page.goto(f"{server['base']}/m/")
    page.wait_for_timeout(600)
    return page, errors, sent


def test_app_microphone_sends_the_spoken_request_to_the_pc(server, browser):
    page, errors, sent = _native_phone(server, browser)
    page.locator("#chipCore.ok").wait_for(timeout=8000)
    page.click("#micBtn")
    page.locator("#stateLine", has_text="Enviado").wait_for(timeout=8000)
    reqs = [m for m in sent if m["type"] == "request"]
    assert reqs and reqs[0]["text"] == "abra o bloco de notas no computador"  # sem o "Sexta-Feira,"
    assert ["listen"] in page.evaluate("window.__calls")
    # pedido falado: a resposta sai falada no celular (sem as aspas «»)
    page.wait_for_timeout(300)
    assert ["speak", "Certo. Abrir aplicativo bloco de notas no PC."] in page.evaluate("window.__calls")
    assert errors == []


def test_app_assistant_settings_talk_to_android(server, browser):
    page, errors, _ = _native_phone(server, browser)
    calls = page.evaluate("window.__calls")
    dev = next(c[1] for c in calls if c[0] == "setDevice")
    assert dev["token"] == server["devices"]["POCO F7"]["token"] and dev["name"] == "POCO F7"
    page.click(".nav[data-page='settings']")
    assert page.locator("#assistBox").is_visible()
    assert page.locator("#relayInput").is_checked() and not page.locator("#wakeInput").is_checked()
    assert "liga o PC" in page.locator("#assistMsg").inner_text()
    page.check("#wakeInput")
    page.click("#wakePcBtn")
    page.evaluate("window.sextaNative({type: 'assistant', wake: true, relay: false, text: 'Ouvindo “Sexta-Feira”.'})")
    assert not page.locator("#relayInput").is_checked()
    calls = page.evaluate("window.__calls")
    assert ["wake", True] in calls and ["wakePc"] in calls
    assert errors == []


def test_app_speaks_and_notifies_with_android(server, browser):
    page, errors, _ = _native_phone(server, browser)
    out = page.evaluate("""async () => {
        const core = await import('./core.js');
        const said = await core.speak('Bom dia');
        const shown = await core.notify('Carregue o celular');
        window.__notifyAnswer = 'denied';
        let blocked = '';
        try { await core.notify('x'); } catch (e) { blocked = e.message; }
        return {said, shown, blocked};
    }""")
    assert out["said"] == "Falando no celular: Bom dia"
    assert out["shown"] == "Notificação mostrada: Carregue o celular"
    assert "bloqueadas" in out["blocked"]
    calls = page.evaluate("window.__calls")
    assert ["speak", "Bom dia"] in calls and ["notify", "Carregue o celular"] in calls
    assert errors == []


def test_app_without_pairing_offers_the_qr_scanner(server, browser):
    page, errors = _page(browser, 412, 915)
    page.add_init_script(FAKE_NATIVE)
    page.goto(f"{server['base']}/m/")
    btn = page.locator("#pairBtn")
    assert btn.is_visible() and btn.inner_text() == "Ler QR Code do PC"
    btn.click()
    assert ["scan"] in page.evaluate("window.__calls")
    assert errors == []


def test_pc_removes_offline_device_with_two_taps(server, browser):
    """O botão Remover só aparece em aparelhos offline e precisa de um segundo toque."""
    import urllib.request
    c = CoreClient(server["base"], TOKEN)
    req = urllib.request.Request(server["base"] + "/api/pair", method="POST",
                                 headers={"Content-Type": "application/json"},
                                 data=json.dumps({"code": c.pairing()["code"], "name": "Celular antigo",
                                                  "kind": "android", "capabilities": actions_for_kind("android")}).encode())
    old = json.loads(urllib.request.urlopen(req).read())
    page, errors = _page(browser)
    page.goto(f"{server['base']}/app/#token={TOKEN}")
    page.locator("#chipCore.ok").wait_for(timeout=8000)
    page.click(".nav[data-page='devices']")
    btn = page.locator(f"[data-remove='{old['device_id']}']")
    btn.click()
    assert "de novo" in btn.inner_text()
    assert any(d["id"] == old["device_id"] for d in c.state()["devices"])  # o 1º toque não remove
    btn.click()
    btn.wait_for(state="detached", timeout=8000)
    assert all(d["id"] != old["device_id"] for d in c.state()["devices"])
    assert errors == []


def test_settings_page_is_shared_and_voice_controls_appear(server, browser):
    page, errors = _page(browser)
    page.goto(f"{server['base']}/app/#token={TOKEN}")
    page.locator("#chipCore.ok").wait_for(timeout=8000)
    page.click(".nav[data-page='settings']")
    page.fill("#nameInput", "Everton")
    page.wait_for_timeout(1200)
    assert CoreClient(server["base"], TOKEN)._call("GET", "/api/settings")["call_name"] == "Everton"
    assert page.locator("#hello").text_content().endswith("Everton.")
    # voz e "só a minha voz" ficam na página Voz
    page.click(".nav[data-page='voice']")
    # sem vozes do Windows (servidor de teste no Linux) a caixa de voz fica escondida
    assert not page.locator("#voiceBox").is_visible()
    # "só a minha voz" sem gravação: recusa e desmarca
    page.click("#ownerInput")
    page.wait_for_timeout(500)
    assert not page.locator("#ownerInput").is_checked()
    assert page.locator("#enrollBtn").is_visible()
    # mudança feita pelo celular aparece no PC sozinha
    CoreClient(server["base"], TOKEN)._call("POST", "/api/settings", {"strictness": "alto"})
    page.locator("#strictInput").evaluate("e => e.blur()")
    page.wait_for_timeout(800)
    assert page.locator("#strictInput").input_value() == "alto"
    CoreClient(server["base"], TOKEN)._call("POST", "/api/settings", {"call_name": "", "strictness": "medio"})
    assert [e for e in errors if "400" not in e] == []   # o 400 é a recusa esperada (sem gravação)


def test_app_qr_scan_on_the_same_page_opens_the_pairing_form(server, browser):
    """No app, o QR abre /m/#pair=… sobre a própria /m/: só o # muda (sem recarregar)."""
    page, errors = _page(browser, 412, 915)
    page.add_init_script(FAKE_NATIVE)
    page.goto(f"{server['base']}/m/")
    assert page.locator("#pairBtn").inner_text() == "Ler QR Code do PC"
    code = CoreClient(server["base"], TOKEN).pairing()["code"]
    page.evaluate(f"location.hash = 'pair={code}'")
    page.locator("#pairBtn", has_text="Conectar").wait_for(timeout=5000)
    page.fill("#pairName", "S20 FE 2")
    page.click("#pairBtn")
    page.wait_for_selector("#pairScreen", state="hidden", timeout=8000)
    assert "#" not in page.url
    assert errors == []


def test_dashboard_widgets_functions_and_search(server, browser):
    page, errors = _page(browser, 1440, 900)
    page.goto(f"{server['base']}/app/#token={TOKEN}")
    page.locator("#chipCore.ok").wait_for(timeout=8000)
    # prontidão, cartões de status e "experimente dizer"
    assert page.locator(".st-card").count() == 6
    assert page.locator("#readyPct").inner_text().endswith("%")
    # um exemplo clicável é enviado como pedido e a própria Sexta-Feira responde
    page.click("#tryChips .say >> nth=8")    # quantos dias faltam pro Natal
    page.locator("#stateLine", has_text="dia").wait_for(timeout=5000)
    page.click("#quick button[data-say='timer de 5 minutos']")
    page.locator("#reminders li", has_text="Timer").wait_for(timeout=5000)
    # funções: ensinar a abrir e textos rápidos (compartilhados)
    page.click(".nav[data-page='functions']")
    assert page.locator(".fn").count() >= 15
    page.fill("#teachName", "painel da tv"); page.fill("#teachTarget", "tv.exemplo.com")
    page.click("#teachForm button[type=submit]")
    page.locator("#teachList li", has_text="https://tv.exemplo.com").wait_for(timeout=5000)
    page.fill("#snipName", "pix"); page.fill("#snipText", "minha-chave-secreta")
    page.click("#snipForm button[type=submit]")
    page.locator("#snipList li", has_text="pix").wait_for(timeout=5000)
    assert "minha-chave-secreta" not in page.locator("#snipList").inner_text()   # não fica exposto na tela
    # música: escolher onde tocar
    page.click(".nav[data-page='music']")
    page.click(".prov[data-prov='spotify']")
    page.locator(".prov[data-prov='spotify'][aria-pressed='true']").wait_for(timeout=5000)
    # busca Ctrl+K leva à página certa
    page.keyboard.press("Control+k")
    page.keyboard.type("textos")
    page.keyboard.press("Enter")
    page.locator(".page.active[data-page='functions']").wait_for(timeout=3000)
    st = CoreClient(server["base"], TOKEN)._call("GET", "/api/settings")
    assert st["music_provider"] == "spotify" and "painel da tv" in st["shortcuts"]
    CoreClient(server["base"], TOKEN)._call("POST", "/api/settings", {"music_provider": "youtube_music", "shortcuts": {}, "snippets": {}})
    assert [e for e in errors if "widgets/weather" not in e and "503" not in e] == []
