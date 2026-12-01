"""Agente do PC: verificação de comandos, listas permitidas e integração real com o Core.

O backend do Windows é substituído por um registrador (FakeBackend): estes testes provam a LÓGICA
do agente e a interoperabilidade de assinatura com o Core. As chamadas Win32 em si só podem ser
validadas num PC com Windows (python -m jarvis_windows check + testes manuais).
"""
import json
import os
import sys

import pytest

from jarvis_protocol import command_sig_fields
from jarvis_security import sign, signing_key_from_token
from jarvis_windows.__main__ import do_pair
from jarvis_windows.agent import AgentConfig, DeviceAgent
from jarvis_windows.backend import BackendError, WindowsBackend

from conftest import Clock, device_ws, drain

TOKEN = "token-de-teste-do-pc"


class FakeBackend:
    START_APPS = [("Spotify", "SpotifyAB.SpotifyMusic_zpdnekdrzrea0!Spotify"),
                  ("Discord", r"C:\Users\eu\AppData\Local\Discord\Update.exe --processStart Discord.exe"),
                  ("Desinstalar Discord", "uninstall-discord"),
                  ("Google Chrome", r"C:\Program Files\Google\Chrome\Application\chrome.exe"),
                  ("Windows PowerShell", "{1AC14E77}\\WindowsPowerShell\\v1.0\\powershell.exe"),
                  ("Prompt de Comando", "{1AC14E77}\\cmd.exe"),
                  ("Steam", r"C:\Program Files (x86)\Steam\steam.exe")]

    def __init__(self):
        self.calls = []

    def installed_apps(self):
        return list(self.START_APPS)

    def volume(self, op, level=None):
        self.calls.append(("volume", op, level)); return "volume ok"

    def media(self, op):
        self.calls.append(("media", op)); return "mídia ok"

    def open_url(self, url):
        self.calls.append(("open_url", url)); return "aberto"

    def open_folder(self, path):
        self.calls.append(("open_folder", path)); return "aberta"

    def set_clipboard(self, text):
        self.calls.append(("clipboard", text))

    def pc_status(self):
        return {"cpu": 91, "mem": 62, "mem_total_gb": 15.7, "mem_used_gb": 9.7, "disk": 70, "disk_free_gb": 120,
                "battery": 80, "charging": True, "uptime_h": 5.2}

    def sleep_pc(self):
        self.calls.append(("sleep",)); return "suspendendo em 2 segundos"

    def launch_installed(self, app_id):
        self.calls.append(("launch_installed", app_id))
        return "aberto pelo menu Iniciar"

    def launch(self, argv):
        self.calls.append(("launch", list(argv)))
        return "processo 4242 iniciado"

    def open_path(self, path):
        self.calls.append(("open_path", path))
        return "aberto"

    def window(self, op):
        self.calls.append(("window", op))
        return "todas as janelas minimizadas"

    def close_active_window(self):
        self.calls.append(("close_active_window",))
        return "pedido de fechamento enviado"

    open_windows = [("Sem título - Bloco de Notas", "notepad.exe"), ("Downloads", "explorer.exe"),
                    ("YouTube - Brave", "brave.exe"), ("Calculadora", "calculatorapp.exe")]

    def close_windows(self, exe_names):
        self.calls.append(("close_windows", None if exe_names is None else sorted(exe_names)))
        wanted = None if exe_names is None else {n.lower() for n in exe_names}
        return [t for t, exe in self.open_windows if wanted is None or exe in wanted]

    def lock(self):
        self.calls.append(("lock",))
        return "tela bloqueada"

    def shutdown(self, delay):
        self.calls.append(("shutdown", delay))
        return f"desligamento agendado em {delay} s"

    def notify(self, title, text):
        self.calls.append(("notify", text))
        return "aviso aberto"

    def speak(self, text):
        self.calls.append(("speak", text))
        return "fala concluída"


@pytest.fixture
def tree(tmp_path):
    docs = tmp_path / "Documentos"
    (docs / "contratos").mkdir(parents=True)
    (docs / ".oculta").mkdir()
    (docs / "relatorio_vendas.pdf").write_text("x")
    (docs / "contratos" / "contrato_aluguel.pdf").write_text("x")
    (docs / "contratos" / "contrato_servico.pdf").write_text("x")
    (docs / ".oculta" / "contrato_secreto.pdf").write_text("x")
    (docs / "instalador.exe").write_text("x")
    (tmp_path / "projeto").mkdir()
    (tmp_path / "segredo.txt").write_text("fora das pastas permitidas")
    return tmp_path


@pytest.fixture
def config(tree):
    return AgentConfig(projects={"default": str(tree / "projeto"), "site": str(tree / "projeto")},
                       editor=["code"], apps={"bloco de notas": ["notepad.exe"]},
                       search_roots=[str(tree / "Documentos")])


@pytest.fixture
def backend():
    return FakeBackend()


@pytest.fixture
def agent(config, backend):
    clock = Clock(1_700_000_000.0)
    return DeviceAgent("pc", TOKEN, config, backend=backend, clock=clock)


def signed(action, params=None, cid="c1", device="pc", token=TOKEN, issued=1_700_000_000.0, ttl=300.0):
    params = params or {}
    expires = issued + ttl
    sig = sign(signing_key_from_token(token), command_sig_fields(cid, device, action, params, issued, expires))
    return {"type": "command", "id": cid, "action": action, "params": params,
            "issued_at": issued, "expires_at": expires, "sig": sig}


def last(replies):
    return [r for r in replies if r["type"] == "result"][-1]


# ------------------------------------------------------------------ verificação de comandos
def test_valid_command_is_acked_then_executed(agent, backend):
    replies = agent.handle_message(signed("lock_screen"))
    assert [r["type"] for r in replies] == ["ack", "result"]
    assert last(replies)["ok"] is True and backend.calls == [("lock",)]


def test_invalid_signature_runs_nothing(agent, backend):
    msg = signed("lock_screen")
    msg["sig"] = "0" * 64
    result = last(agent.handle_message(msg))
    assert result["ok"] is False and "Assinatura" in result["detail"] and backend.calls == []


def test_tampered_params_run_nothing(agent, backend):
    msg = signed("open_app", {"app": "bloco de notas"})
    msg["params"] = {"app": "cmd"}  # trocado depois de assinado
    assert last(agent.handle_message(msg))["ok"] is False and backend.calls == []


def test_command_signed_with_another_token_is_refused(agent, backend):
    result = last(agent.handle_message(signed("lock_screen", token="token-de-outro-dispositivo")))
    assert result["ok"] is False and backend.calls == []


def test_command_addressed_to_another_device_is_refused(agent, backend):
    result = last(agent.handle_message(signed("lock_screen", device="poco-f7")))
    assert result["ok"] is False and backend.calls == []


def test_expired_command_is_refused(agent, backend):
    msg = signed("lock_screen", ttl=60)
    agent.clock.advance(60 + agent.config.skew_tolerance + 1)
    result = last(agent.handle_message(msg))
    assert result["ok"] is False and "expirado" in result["detail"] and backend.calls == []


def test_replay_does_not_execute_twice(agent, backend):
    msg = signed("lock_screen")
    first = last(agent.handle_message(msg))
    again = agent.handle_message(msg)
    assert again == [first] and backend.calls == [("lock",)]


def test_malformed_and_unknown_actions_are_refused(agent, backend):
    assert last(agent.handle_message({"type": "command", "id": "x1", "action": 5, "params": []}))["ok"] is False
    for action in ("format_disk", "run_shell", "exec"):
        msg = signed(action, cid=f"c-{action}")
        result = last(agent.handle_message(msg))
        assert result["ok"] is False and "não é suportada" in result["detail"]
    assert backend.calls == []


def test_extra_params_are_refused_even_when_signed(agent, backend):
    msg = signed("lock_screen", {"cmd": "del /s /q C:\\"})
    result = last(agent.handle_message(msg))
    assert result["ok"] is False and "Parâmetros recusados" in result["detail"] and backend.calls == []


def test_halt_blocks_until_resume(agent, backend):
    agent.handle_message({"type": "halt", "reason": "emergência"})
    blocked = last(agent.handle_message(signed("lock_screen", cid="a")))
    assert blocked["ok"] is False and "emergência" in blocked["detail"] and backend.calls == []
    agent.handle_message({"type": "resume"})
    assert last(agent.handle_message(signed("lock_screen", cid="b")))["ok"] is True


def test_welcome_with_panic_starts_halted(agent, backend):
    agent.handle_message({"type": "welcome", "device_id": "pc", "panic": True})
    assert last(agent.handle_message(signed("lock_screen")))["ok"] is False and backend.calls == []


# ------------------------------------------------------------------------- listas permitidas
def test_open_project_uses_only_configured_path(agent, backend, tree):
    result = last(agent.handle_message(signed("open_project", {"project": "site"})))
    assert result["ok"] and backend.calls == [("launch", ["code", str(tree / "projeto")])]
    assert "não é verificada" in result["detail"]  # não finge ter confirmado a janela


def test_open_project_default_and_unknown(agent, backend):
    assert last(agent.handle_message(signed("open_project", cid="d1")))["ok"] is True
    result = last(agent.handle_message(signed("open_project", {"project": "../../etc"}, cid="d2")))
    assert result["ok"] is False and "não está configurado" in result["detail"]
    assert len(backend.calls) == 1


def test_open_project_without_editor_opens_the_folder(config, backend, tree):
    config.editor = []
    agent = DeviceAgent("pc", TOKEN, config, backend=backend, clock=Clock(1_700_000_000.0))
    assert last(agent.handle_message(signed("open_project")))["ok"]
    assert backend.calls == [("open_path", str(tree / "projeto"))]


def test_open_project_reports_missing_folder_and_no_config(config, backend, tree):
    config.projects["default"] = str(tree / "nao_existe")
    agent = DeviceAgent("pc", TOKEN, config, backend=backend, clock=Clock(1_700_000_000.0))
    assert "não existe" in last(agent.handle_message(signed("open_project")))["detail"]
    config.projects.clear()
    assert "Nenhum projeto configurado" in last(agent.handle_message(signed("open_project", cid="c2")))["detail"]
    assert backend.calls == []


def test_open_app_from_allowlist_or_start_menu_never_shells(agent, backend):
    ok = last(agent.handle_message(signed("open_app", {"app": "Bloco de Notas"}, cid="a1")))
    assert ok["ok"] and backend.calls == [("launch", ["notepad.exe"])]
    for evil in ("cmd", "powershell -c calc", "notepad; calc", "C:\\Windows\\System32\\cmd.exe",
                 "prompt de comando", "windows powershell", "terminal"):
        result = last(agent.handle_message(signed("open_app", {"app": evil}, cid=f"e-{evil}")))
        assert result["ok"] is False, evil
    assert len(backend.calls) == 1


def test_open_any_installed_app_by_name(agent, backend):
    r = last(agent.handle_message(signed("open_app", {"app": "Spotify"}, cid="s1")))
    assert r["ok"] and "Spotify" in r["detail"]
    assert backend.calls[-1] == ("launch_installed", "SpotifyAB.SpotifyMusic_zpdnekdrzrea0!Spotify")
    last(agent.handle_message(signed("open_app", {"app": "o discord"}, cid="s2")))
    assert "Discord.exe" in backend.calls[-1][1] and "uninstall" not in backend.calls[-1][1]
    last(agent.handle_message(signed("open_app", {"app": "chrome"}, cid="s3")))
    assert backend.calls[-1][1].endswith("chrome.exe")
    r = last(agent.handle_message(signed("open_app", {"app": "photoshop"}, cid="s4")))
    assert r["ok"] is False and "Não encontrei" in r["detail"]


def test_match_installed_prefers_the_real_app():
    from jarvis_windows.agent import match_installed
    apps = [("Steam", "steam.exe"), ("Steam Link", "link"), ("Desinstalar Steam", "x")]
    assert match_installed("steam", apps) == ("Steam", "steam.exe")
    assert match_installed("steam link", apps) == ("Steam Link", "link")
    assert match_installed("", apps) is None


def test_search_files_stays_in_roots_and_skips_hidden(agent):
    result = last(agent.handle_message(signed("search_files", {"query": "contrato"})))
    assert result["ok"] and "contrato_aluguel.pdf" in result["detail"] and "contrato_servico.pdf" in result["detail"]
    assert "secreto" not in result["detail"] and "segredo" not in result["detail"]
    none = last(agent.handle_message(signed("search_files", {"query": "inexistente"}, cid="s2")))
    assert none["ok"] and "Nenhum arquivo" in none["detail"]


def test_search_ignores_accents_and_case(agent, tree):
    (tree / "Documentos" / "Relatório Final.docx").write_text("x")
    result = last(agent.handle_message(signed("search_files", {"query": "RELATORIO final"})))
    assert "Relatório Final.docx" in result["detail"]


def test_open_file_by_name_and_ambiguity(agent, backend, tree):
    ok = last(agent.handle_message(signed("open_file", {"file": "relatorio"}, cid="f1")))
    assert ok["ok"] and backend.calls == [("open_path", str(tree / "Documentos" / "relatorio_vendas.pdf"))]
    ambiguous = last(agent.handle_message(signed("open_file", {"file": "contrato"}, cid="f2")))
    assert ambiguous["ok"] is False and "mais específico" in ambiguous["detail"]
    assert len(backend.calls) == 1


def test_open_file_refuses_paths_outside_roots(agent, backend, tree):
    docs = tree / "Documentos"
    for path in (str(tree / "segredo.txt"), str(docs / ".." / "segredo.txt")):
        result = last(agent.handle_message(signed("open_file", {"file": path}, cid=f"o-{len(path)}")))
        assert result["ok"] is False and "fora das pastas" in result["detail"]
    assert backend.calls == []


@pytest.mark.skipif(sys.platform == "win32", reason="symlinks exigem privilégio no Windows")
def test_open_file_refuses_symlink_escaping_roots(agent, backend, tree):
    link = tree / "Documentos" / "atalho.txt"
    link.symlink_to(tree / "segredo.txt")
    result = last(agent.handle_message(signed("open_file", {"file": str(link)})))
    assert result["ok"] is False and "fora das pastas" in result["detail"] and backend.calls == []


def test_open_file_never_opens_executables(agent, backend, tree):
    result = last(agent.handle_message(signed("open_file", {"file": str(tree / "Documentos" / "instalador.exe")})))
    assert result["ok"] is False and "executáveis" in result["detail"] and backend.calls == []


def test_simple_actions_reach_the_backend(agent, backend):
    for i, (action, params) in enumerate([("window", {"op": "minimize_all"}), ("close_window", {}),
                                          ("notify", {"text": "olá"}), ("speak", {"text": "oi"}),
                                          ("shutdown_pc", {})]):
        assert last(agent.handle_message(signed(action, params, cid=f"x{i}")))["ok"] is True
    assert backend.calls == [("window", "minimize_all"), ("close_active_window",), ("notify", "olá"),
                             ("speak", "oi"), ("shutdown", 60)]


def test_backend_failure_is_reported_not_hidden(config):
    class Broken(FakeBackend):
        def lock(self):
            raise BackendError("O Windows não bloqueou a tela.")

    agent = DeviceAgent("pc", TOKEN, config, backend=Broken(), clock=Clock(1_700_000_000.0))
    result = last(agent.handle_message(signed("lock_screen")))
    assert result["ok"] is False and "não bloqueou" in result["detail"]


def test_unexpected_exception_does_not_crash_agent(config):
    class Exploding(FakeBackend):
        def lock(self):
            raise ZeroDivisionError("boom")

    agent = DeviceAgent("pc", TOKEN, config, backend=Exploding(), clock=Clock(1_700_000_000.0))
    result = last(agent.handle_message(signed("lock_screen")))
    assert result["ok"] is False and "Erro interno" in result["detail"]
    assert last(agent.handle_message(signed("lock_screen", cid="c2")))["ok"] is False  # segue funcionando


def test_agent_declares_only_windows_actions(agent):
    from jarvis_protocol import actions_for_kind
    assert set(agent.capabilities) == set(actions_for_kind("windows"))
    assert set(agent.capabilities) >= {"volume", "media", "open_url", "pc_status", "sleep_pc"}
    assert set(agent.capabilities) - {"volume", "media", "open_url", "open_folder", "copy_text", "gen_password",
                                      "pc_status", "sleep_pc"} == {"open_project", "open_app", "search_files", "open_file", "window",
                                       "close_window", "close_app", "close_all_windows", "lock_screen", "shutdown_pc",
                                       "notify", "speak"}


# ------------------------------------------------------------------------------ configuração
def test_config_loads_toml(tmp_path):
    toml = tmp_path / "pc_agent.toml"
    toml.write_text('[projects]\n"Meu Site" = "~/dev/site"\n[editor]\ncommand = ["code", "-n"]\n'
                    '[apps]\nNavegador = ["firefox.exe"]\nruim = "firefox.exe"\n'
                    '[search]\nroots = ["~/Docs"]\n[security]\nclock_skew_seconds = 30\n', encoding="utf-8")
    cfg = AgentConfig.load(toml)
    assert list(cfg.projects) == ["meu site"] and cfg.projects["meu site"].endswith(os.path.join("dev", "site"))
    assert cfg.editor == ["code", "-n"] and cfg.apps["navegador"] == ["firefox.exe"]
    assert "ruim" not in cfg.apps and "notepad" in cfg.apps  # lista inválida ignorada; padrões mantidos
    assert cfg.skew_tolerance == 30.0 and len(cfg.search_roots) == 1


def test_config_without_file_uses_safe_defaults(tmp_path):
    cfg = AgentConfig.load(tmp_path / "nao_existe.toml")
    assert cfg.projects == {} and "calculadora" in cfg.apps and cfg.search_roots


# ----------------------------------------------------------------- backend real (no que o Linux permite)
def test_windows_only_operations_fail_cleanly_elsewhere():
    if sys.platform == "win32":
        pytest.skip("este teste valida o comportamento fora do Windows")
    backend = WindowsBackend()
    for call in (lambda: backend.lock(), lambda: backend.shutdown(60), lambda: backend.open_path("/tmp"),
                 lambda: backend.window("minimize_all"), lambda: backend.notify("t", "x")):
        with pytest.raises(BackendError, match="só está disponível no Windows"):
            call()


@pytest.mark.skipif(sys.platform == "win32", reason="usa utilitários POSIX")
def test_launch_runs_a_real_process_without_shell():
    backend = WindowsBackend()
    assert "iniciado" in backend.launch(["true"])
    with pytest.raises(BackendError, match="código 1"):
        backend.launch(["false"])
    with pytest.raises(BackendError, match="não encontrado"):
        backend.launch(["programa-que-nao-existe-jarvis"])


# ------------------------------------------------------------------------------ Core <-> agente
def _pc_agent(device, config, backend):
    return DeviceAgent(device["id"], device["token"], config, backend=backend, clock=Clock(1_700_000_000.0))


def _pump(ws, agent):
    """Entrega ao agente o que o Core enviou e devolve ao Core as respostas do agente."""
    for msg in drain(ws):
        for reply in agent.handle_message(msg):
            ws.send_json(reply)
    drain(ws)


def _cmd(client, admin, cid):
    return next(c for c in client.get("/api/state", headers=admin).json()["commands"] if c["id"] == cid)


def test_end_to_end_open_my_project_on_the_computer(client, admin, fleet, config, backend, clock):
    """O pedido do Device Center: «JARVIS, abra meu projeto no computador.» — Core assina, agente verifica e executa."""
    agent = _pc_agent(fleet["pc"], config, backend)
    clock.t = agent.clock.t  # mesma hora para o Core e para o agente
    with device_ws(client, fleet["pc"]) as ws:
        agent.handle_message({"type": "welcome", "device_id": fleet["pc"]["id"], "panic": False})
        drain(ws)
        cmd = client.post("/api/commands", headers=admin,
                          json={"text": "JARVIS, abra meu projeto no computador."}).json()
        assert cmd["action"] == "open_project" and cmd["target"] == "pc" and cmd["status"] == "sent"
        _pump(ws, agent)
    done = _cmd(client, admin, cmd["id"])
    assert done["status"] == "done"
    assert backend.calls == [("launch", ["code", config.projects["default"]])]
    assert "Editor iniciado" in done["result"]["detail"]


def test_end_to_end_offline_queue_is_delivered_and_executed_on_reconnect(client, admin, fleet, config, backend, clock):
    agent = _pc_agent(fleet["pc"], config, backend)
    clock.t = agent.clock.t
    cmd = client.post("/api/commands", headers=admin, json={"text": "bloqueie a tela do computador"}).json()
    assert cmd["status"] == "queued" and backend.calls == []
    with device_ws(client, fleet["pc"]) as ws:
        _pump(ws, agent)
    assert _cmd(client, admin, cmd["id"])["status"] == "done" and backend.calls == [("lock",)]


def test_end_to_end_sensitive_command_needs_confirmation_before_reaching_the_pc(client, admin, fleet, config, backend, clock):
    agent = _pc_agent(fleet["pc"], config, backend)
    clock.t = agent.clock.t
    with device_ws(client, fleet["pc"]) as ws:
        drain(ws)
        cmd = client.post("/api/commands", headers=admin, json={"text": "desligue o computador"}).json()
        assert cmd["status"] == "pending_confirmation"
        _pump(ws, agent)
        assert backend.calls == []  # nada chegou ao PC sem confirmação
        client.post(f"/api/commands/{cmd['id']}/confirm", headers=admin, json={"approve": True})
        _pump(ws, agent)
    assert _cmd(client, admin, cmd["id"])["status"] == "done" and backend.calls == [("shutdown", 60)]


def test_end_to_end_agent_failure_shows_as_failed_in_panel(client, admin, fleet, config, backend, clock):
    config.projects["default"] = "/caminho/que/nao/existe"
    agent = _pc_agent(fleet["pc"], config, backend)
    clock.t = agent.clock.t
    with device_ws(client, fleet["pc"]) as ws:
        drain(ws)
        cmd = client.post("/api/commands", headers=admin, json={"text": "abra meu projeto no computador"}).json()
        _pump(ws, agent)
    failed = _cmd(client, admin, cmd["id"])
    assert failed["status"] == "failed" and "não existe" in failed["result"]["detail"] and backend.calls == []


def test_end_to_end_emergency_halts_the_agent(client, admin, fleet, config, backend, clock):
    agent = _pc_agent(fleet["pc"], config, backend)
    clock.t = agent.clock.t
    with device_ws(client, fleet["pc"]) as ws:
        drain(ws)
        client.post("/api/emergency", headers=admin)
        _pump(ws, agent)
        assert agent.halted is True
        assert last(agent.handle_message(signed("lock_screen", device=fleet["pc"]["id"],
                                                token=fleet["pc"]["token"], issued=clock.t)))["ok"] is False
        client.post("/api/emergency/clear", headers=admin)
        _pump(ws, agent)
        assert agent.halted is False
    assert backend.calls == []


# ------------------------------------------------------------------------------------ pareamento
def test_do_pair_stores_credentials_and_refuses_overwrite(client, admin, tmp_path):
    def post(url, payload):
        r = client.post(url.replace("http://core", ""), json=payload)
        return r.status_code, r.json()

    code = client.post("/api/pairing", headers=admin).json()["code"]
    body = do_pair("http://core", code, "Meu PC", tmp_path, post=post)
    creds = json.loads((tmp_path / "pc_device.json").read_text(encoding="utf-8"))
    assert creds["device_id"] == body["device_id"] == "meu-pc" and creds["core_url"] == "http://core"
    assert client.get("/api/state", headers=admin).json()["devices"][0]["kind"] == "windows"
    with pytest.raises(SystemExit, match="--force"):
        do_pair("http://core", code, "Meu PC", tmp_path, post=post)
    with pytest.raises(SystemExit, match="recusado"):  # código já usado
        do_pair("http://core", code, "Meu PC", tmp_path, post=post, force=True)



# ------------------------------------------------------------------ nomes de apps e fechar (pedidos reais do POCO F7)
def test_app_names_accept_natural_variations():
    from jarvis_windows.agent import DEFAULT_APPS, match_app
    for said in ("explorador de arquivos", "Explorador de Arquivos", "o explorador", "gerenciador de arquivos",
                 "meus arquivos", "Windows Explorer"):
        assert match_app(said, DEFAULT_APPS)[1] == ["explorer.exe"], said
    assert match_app("o bloco de notas", DEFAULT_APPS)[1] == ["notepad.exe"]
    assert match_app("aplicativo calculadora", DEFAULT_APPS)[1] == ["calc.exe"]
    assert match_app("gerenciador de tarefas", DEFAULT_APPS)[1] == ["taskmgr.exe"]
    assert match_app("photoshop", DEFAULT_APPS) is None


def test_open_file_explorer_by_its_full_name():
    backend = FakeBackend()
    agent = DeviceAgent("pc", TOKEN, AgentConfig(), backend=backend, clock=Clock(1_700_000_000.0))
    r = last(agent.handle_message(signed("open_app", {"app": "explorador de arquivos"})))
    assert r["ok"] is True and backend.calls == [("launch", ["explorer.exe"])]


def test_close_app_by_allowlisted_name_and_by_program_name():
    backend = FakeBackend()
    agent = DeviceAgent("pc", TOKEN, AgentConfig(), backend=backend, clock=Clock(1_700_000_000.0))
    r = last(agent.handle_message(signed("close_app", {"app": "a calculadora"}, cid="a")))
    assert r["ok"] and backend.calls[-1] == ("close_windows", ["calc.exe", "calculatorapp.exe"]) and "Calculadora" in r["detail"]
    r = last(agent.handle_message(signed("close_app", {"app": "o Brave"}, cid="b")))
    assert r["ok"] and backend.calls[-1] == ("close_windows", ["brave.exe"]) and "YouTube - Brave" in r["detail"]
    r = last(agent.handle_message(signed("close_app", {"app": "spotify"}, cid="c")))
    assert r["ok"] is False and "Nenhuma janela" in r["detail"]


def test_close_all_windows_reports_what_was_asked_to_close(agent, backend):
    r = last(agent.handle_message(signed("close_all_windows")))
    assert r["ok"] and backend.calls == [("close_windows", None)]
    assert "4 janela(s)" in r["detail"] and "não salvo" in r["detail"]


def test_end_to_end_close_everything_from_the_phone_needs_confirmation(client, admin, fleet, config, backend, clock):
    """«Fechar todas as páginas do computador», pedido pelo celular: só fecha depois do clique no PC."""
    agent = _pc_agent(fleet["pc"], config, backend)
    clock.t = agent.clock.t
    with device_ws(client, fleet["pc"]) as pc, device_ws(client, fleet["poco"]) as phone:
        agent.handle_message({"type": "welcome", "device_id": fleet["pc"]["id"], "panic": False})
        drain(pc), drain(phone)
        phone.send_json({"type": "request", "rid": "r", "text": "Fechar todas as páginas do computador"})
        reply = phone.receive_json()
        assert reply["status"] == "pending_confirmation" and reply["target_name"] == "PC"
        _pump(pc, agent)
        assert backend.calls == []  # nada fechado sem confirmação
        client.post(f"/api/commands/{reply['id']}/confirm", headers=admin, json={"approve": True})
        _pump(pc, agent)
    assert _cmd(client, admin, reply["id"])["status"] == "done"
    assert backend.calls == [("close_windows", None)]


def test_everyday_pc_actions(agent, backend):
    r = last(agent.handle_message(signed("volume", {"op": "set", "level": "40"}, cid="v1")))
    assert r["ok"] and backend.calls[-1] == ("volume", "set", 40)
    assert last(agent.handle_message(signed("media", {"op": "next"}, cid="m1")))["ok"]
    r = last(agent.handle_message(signed("pc_status", cid="p1")))
    assert r["ok"] and "processador em 91%" in r["detail"] and "Dica" in r["detail"]
    r = last(agent.handle_message(signed("gen_password", {"length": "20"}, cid="g1")))
    pwd = backend.calls[-1][1]
    assert r["ok"] and len(pwd) == 20 and pwd not in r["detail"]          # nunca aparece no histórico
    r = last(agent.handle_message(signed("copy_text", {"text": "chave-pix", "name": "pix"}, cid="c1")))
    assert r["ok"] and backend.calls[-1] == ("clipboard", "chave-pix")


def test_open_url_only_opens_https_sites(agent, backend):
    ok = last(agent.handle_message(signed("open_url", {"url": "https://www.youtube.com/", "title": "YouTube"}, cid="u1")))
    assert ok["ok"] and backend.calls[-1] == ("open_url", "https://www.youtube.com/")
    for i, evil in enumerate(("http://exemplo.com", "file:///C:/Windows/System32/cmd.exe", "javascript:alert(1)",
                              "ms-settings:", "https://exemplo.com/ \"&calc", "C:\\Windows\\notepad.exe")):
        r = last(agent.handle_message(signed("open_url", {"url": evil}, cid=f"e{i}")))
        assert r["ok"] is False, evil
    assert len([c for c in backend.calls if c[0] == "open_url"]) == 1


def test_open_folder_must_exist(agent, backend, tmp_path):
    r = last(agent.handle_message(signed("open_folder", {"path": str(tmp_path), "name": "Teste"}, cid="f1")))
    assert r["ok"] and backend.calls[-1] == ("open_folder", str(tmp_path))
    r = last(agent.handle_message(signed("open_folder", {"path": str(tmp_path / "nao"), "name": "X"}, cid="f2")))
    assert r["ok"] is False and "não existe" in r["detail"]
