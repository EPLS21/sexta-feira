"""Programa desktop: cliente da API contra um Core real, pareamento do próprio PC e a janela (Tk simulado).

A camada Tkinter NÃO pôde ser aberta de verdade nos testes (este ambiente não tem Tk): o teste da janela usa um Tk
simulado e só prova a lógica (estado -> desenho, botões, ações), não a aparência.
"""
import socket
import time
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from jarvis_core.app import create_app
from jarvis_windows import desktop, gui
from jarvis_windows.gui import ClientError, CoreClient

TOKEN = "test-admin-token-0123456789"


@pytest.fixture
def live_core(settings):
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    base = f"http://127.0.0.1:{port}"
    core = desktop.CoreThread(create_app(settings), "127.0.0.1", port)
    core.start()
    assert desktop.wait_for_core(base, 10)
    yield base
    core.stop()


def test_core_thread_starts_serves_and_stops(settings):
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    base = f"http://127.0.0.1:{port}"
    assert desktop.core_is_up(base) is False
    core = desktop.CoreThread(create_app(settings), "127.0.0.1", port)
    core.start()
    try:
        assert desktop.wait_for_core(base, 10) is True
    finally:
        core.stop()
    assert not core.thread.is_alive()
    assert desktop.core_is_up(base) is False


def test_agent_thread_is_not_started_when_pc_is_not_paired(tmp_path):
    assert desktop.start_agent_thread(tmp_path) is None


def test_client_full_flow_against_real_core(live_core):
    c = CoreClient(live_core, TOKEN)
    assert c.state()["devices"] == []
    code = c.pairing()["code"]
    assert len(code) == 9
    cmd = c.submit("diga oi")
    assert cmd["status"] == "rejected"  # nenhum dispositivo pareado
    assert c.state()["commands"][0]["text"] == "diga oi"
    assert c.emergency()["panic"] is True and c.state()["panic"] is True
    assert c.clear_emergency()["panic"] is False


def test_client_errors_are_readable(live_core):
    with pytest.raises(ClientError, match="Token de administrador"):
        CoreClient(live_core, "token-errado").state()
    with pytest.raises(ClientError, match="não encontrado"):
        CoreClient(live_core, TOKEN).cancel("inexistente")
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        dead = s.getsockname()[1]
    with pytest.raises(ClientError, match="Sem conexão"):
        CoreClient(f"http://127.0.0.1:{dead}", TOKEN, timeout=1).state()


def test_pair_this_pc_pairs_through_the_window_flow(live_core, tmp_path, monkeypatch):
    started = []
    monkeypatch.setattr(desktop, "start_agent_thread", lambda root, *a: started.append(root))
    c = CoreClient(live_core, TOKEN)
    desktop.pair_this_pc(live_core, TOKEN, c.pairing()["code"], root=tmp_path)
    assert (tmp_path / "CONFIG" / "pc_device.json").is_file() and started == [tmp_path]
    dev = c.state()["devices"][0]
    assert dev["name"] == "PC" and dev["kind"] == "windows"
    with pytest.raises(ClientError):  # código já usado
        desktop.pair_this_pc(live_core, TOKEN, "AAAA-BBBB", root=tmp_path)


def test_text_helpers():
    assert gui.ai_text({"enabled": False})[0] == "IA local desativada"
    assert gui.ai_text({"enabled": True, "online": True})[0] == "IA local conectada"
    assert gui.ai_text({"enabled": True, "online": False})[0] == "IA local offline"
    assert gui.device_status({"online": True}) == "Online" and gui.device_status({}) == "Offline"
    meta = gui.command_meta({"summary": "Abrir projeto", "target_name": "PC", "source": "ia"})
    assert meta == "Abrir projeto · em PC · interpretado pela IA"
    assert gui.command_meta({"summary": "—"}) == ""
    pts = gui.device_layout(3, 100, 100, 50)
    assert len(pts) == 3 and pts[0] == pytest.approx((100, 50))


# ------------------------------------------------------------------ janela com Tk simulado
class FakeClient:
    def __init__(self):
        self.calls = []

    def state(self): return {"devices": [], "commands": [], "panic": False, "ai": {}}
    def submit(self, text, target=None):
        self.calls.append(("submit", text, target))
        return {"status": "queued", "summary": "Abrir projeto", "target_name": "PC"}
    def decide(self, cid, approve): self.calls.append(("decide", cid, approve)); return {}
    def cancel(self, cid): self.calls.append(("cancel", cid)); return {}
    def emergency(self): self.calls.append(("emergency",)); return {"panic": True}
    def clear_emergency(self): self.calls.append(("clear",)); return {"panic": False}
    def pairing(self): return {"code": "ABCD-2345"}


STATE = {
    "panic": False, "ai": {"enabled": True, "online": True},
    "devices": [{"id": "pc", "name": "PC", "kind": "windows", "online": True, "queued": 0},
                {"id": "poco-f7", "name": "POCO F7", "kind": "android", "online": False, "queued": 2}],
    "commands": [
        {"id": "c1", "created_at": 1_700_000_000.0, "text": "desligue o computador", "summary": "Desligar o computador",
         "target_name": "PC", "source": "regras", "status": "pending_confirmation", "result": None},
        {"id": "c2", "created_at": 1_700_000_001.0, "text": "diga oi", "summary": "Falar: oi", "target_name": "POCO F7",
         "source": "regras", "status": "queued", "result": None},
        {"id": "c3", "created_at": 1_700_000_002.0, "text": "abra o bloco de notas", "summary": "—", "target_name": None,
         "source": "regras", "status": "rejected",
         "result": {"ok": False, "detail": "Em qual dispositivo? PC, POCO F7.", "candidates": ["pc", "poco-f7"]}},
    ],
}


@pytest.fixture
def window(monkeypatch):
    fake_tk = MagicMock()
    for widget in ("Tk", "Frame", "Label", "Button", "Canvas", "Text", "Entry", "Scrollbar", "Radiobutton", "Toplevel"):
        getattr(fake_tk, widget).side_effect = lambda *a, **k: MagicMock()  # cada widget é um objeto distinto
    monkeypatch.setattr(gui, "tk", fake_tk)
    client = FakeClient()
    win = gui.JarvisWindow(client)
    win.canvas.winfo_width.return_value = 800
    win.canvas.winfo_height.return_value = 500
    win.entry.get.return_value = "  abra meu projeto  "
    win.target.get.return_value = "auto"
    yield SimpleNamespace(win=win, tk=fake_tk, client=client)
    win._closing = True


def _settle(win, rounds=20):
    for _ in range(rounds):
        time.sleep(0.05)
        try:
            while True:
                done, res, err = win.inbox.get_nowait()
                if done:
                    done(res, err)
        except Exception:
            pass


def test_window_draws_devices_and_history_from_state(window):
    win = window.win
    win._on_state(STATE, None)
    texts = [c.kwargs.get("text") for c in win.canvas.create_text.call_args_list]
    assert "PC" in texts and "POCO F7" in texts and "Online" in texts and "Offline · 2 na fila" in texts
    assert win.canvas.create_oval.call_count == 2
    shown = "".join(c.args[1] for c in win.hist.insert.call_args_list if len(c.args) > 1 and isinstance(c.args[1], str))
    assert "desligue o computador" in shown and "Aguardando confirmação" in shown
    assert "Ação sensível" in shown and "Em qual dispositivo?" in shown
    labels = [c.kwargs.get("text") for c in window.tk.Button.call_args_list]
    assert {"Confirmar", "Recusar", "Cancelar", "Enviar para PC", "Enviar para POCO F7"} <= set(labels)
    assert win.core_pill.configure.call_args.kwargs["text"] == "Núcleo conectado"
    assert win.ai_pill.configure.call_args.kwargs["text"] == "IA local conectada"


def test_window_shows_offline_core_and_keeps_last_state(window):
    win = window.win
    win._on_state(STATE, None)
    win._on_state(None, "offline")
    assert win.core_pill.configure.call_args.kwargs["text"] == "Sem conexão com o núcleo"
    assert win.state is STATE


def test_window_does_not_redraw_when_nothing_changed(window):
    win = window.win
    win._on_state(STATE, None)
    n = win.hist.insert.call_count
    win._on_state(STATE, None)
    assert win.hist.insert.call_count == n


def test_window_send_sends_trimmed_text_and_clears_entry(window):
    win = window.win
    win.send()
    _settle(win)
    assert ("submit", "abra meu projeto", "auto") in window.client.calls
    win.entry.delete.assert_called()


def test_window_empty_command_is_not_sent(window):
    win = window.win
    win.entry.get.return_value = "   "
    win.send()
    _settle(win, 4)
    assert not [c for c in window.client.calls if c[0] == "submit"]
    assert win.feedback.configure.call_args.kwargs["text"] == "Escreva o que o JARVIS deve fazer."


def test_window_confirm_cancel_and_emergency_reach_the_core(window):
    win = window.win
    win.decide(STATE["commands"][0], True)
    win.decide(STATE["commands"][0], False)
    win.cancel(STATE["commands"][1])
    win.toggle_emergency()
    win.state = {**STATE, "panic": True}
    win.toggle_emergency()
    _settle(win)
    assert ("decide", "c1", True) in window.client.calls and ("decide", "c1", False) in window.client.calls
    assert ("cancel", "c2") in window.client.calls
    assert ("emergency",) in window.client.calls and ("clear",) in window.client.calls


def test_window_without_tk_refuses_cleanly(monkeypatch):
    monkeypatch.setattr(gui, "tk", None)
    with pytest.raises(RuntimeError, match="Tkinter"):
        gui.JarvisWindow(FakeClient())


# ------------------------------------------------------------------ voz na janela (Tk e microfone simulados)
class FakeListener:
    def __init__(self, on_event):
        self.on_event, self.started, self.stopped = on_event, False, False
        self.thread = SimpleNamespace(is_alive=lambda: not self.stopped)

    def start(self): self.started = True
    def stop(self, timeout=0): self.stopped = True


@pytest.fixture
def voice_window(monkeypatch):
    fake_tk = MagicMock()
    for widget in ("Tk", "Frame", "Label", "Button", "Canvas", "Text", "Entry", "Scrollbar", "Radiobutton", "Toplevel"):
        getattr(fake_tk, widget).side_effect = lambda *a, **k: MagicMock()
    monkeypatch.setattr(gui, "tk", fake_tk)
    made = []
    client = FakeClient()
    win = gui.JarvisWindow(client, voice_factory=lambda cb: made.append(FakeListener(cb)) or made[-1])
    win.target.get.return_value = "auto"
    yield SimpleNamespace(win=win, client=client, made=made)
    win._closing = True


def test_voice_command_is_sent_like_typed_text(voice_window):
    w = voice_window.win
    w.toggle_mic()
    listener = voice_window.made[0]
    assert listener.started and w.mic_btn.configure.call_args.kwargs["text"] == "Ouvindo"
    w.entry.get.return_value = "abra o bloco de notas"  # o que _on_voice inseriu na caixa
    listener.on_event("partial", "jarvis abra")
    listener.on_event("command", "abra o bloco de notas")
    _settle(w)
    w.entry.insert.assert_called_with(0, "abra o bloco de notas")
    assert ("submit", "abra o bloco de notas", "auto") in voice_window.client.calls


def test_voice_never_confirms_sensitive_actions(voice_window):
    w = voice_window.win
    w.toggle_mic()
    w.entry.get.return_value = "confirmo"
    voice_window.made[0].on_event("command", "confirmo")
    _settle(w)
    assert not [c for c in voice_window.client.calls if c[0] == "decide"]  # só o clique confirma


def test_voice_error_turns_mic_off_with_instructions(voice_window):
    w = voice_window.win
    w.toggle_mic()
    voice_window.made[0].on_event("error", "O modelo de voz ainda não foi baixado. Rode instalar_voz.bat.")
    _settle(w)
    assert w.listener is None
    assert w.mic_btn.configure.call_args.kwargs["text"] == "Microfone desligado"
    assert "instalar_voz.bat" in w.feedback.configure.call_args.kwargs["text"]


def test_voice_factory_failure_is_shown_and_mic_stays_off(monkeypatch, voice_window):
    w = voice_window.win
    from jarvis_windows.voice import VoiceError

    def broken(cb):
        raise VoiceError("O pacote de voz não está instalado. Rode instalar_voz.bat.")
    w.voice_factory = broken
    w.toggle_mic()
    assert w.listener is None and "pacote de voz" in w.feedback.configure.call_args.kwargs["text"]


def test_mic_toggle_off_and_close_stop_the_listener(voice_window):
    w = voice_window.win
    w.toggle_mic()
    first = voice_window.made[0]
    w.toggle_mic()
    assert first.stopped and w.listener is None
    w.toggle_mic()
    w.close()
    assert voice_window.made[1].stopped
