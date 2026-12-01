"""Programa Sexta-Feira para o PC: janela nativa (Qt; Tkinter como plano B) que liga tudo por dentro.

  pythonw WINDOWS\\jarvis_windows\\desktop.py

1. Inicia o Core (se ainda não estiver rodando nesta porta);
2. inicia o agente do PC, se este PC já estiver pareado;
3. abre a janela do Device Center;
4. quando a janela é fechada, encerra o Core e o agente.
"""
from __future__ import annotations

import asyncio
import ctypes
import json
import socket
import logging
import sys
import threading
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from bootstrap import setup_paths  # noqa: E402

setup_paths()

log = logging.getLogger("jarvis.desktop")


def core_is_up(base_url: str, timeout: float = 1.0) -> bool:
    try:
        with urllib.request.urlopen(base_url + "/health", timeout=timeout) as resp:
            return resp.status == 200
    except OSError:
        return False


def wait_for_core(base_url: str, seconds: float = 15.0) -> bool:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if core_is_up(base_url):
            return True
        time.sleep(0.2)
    return False


class CoreThread:
    """Roda o Core (uvicorn) em uma thread, com parada limpa. Guarda o motivo se ele não subir."""

    def __init__(self, app, host: str, port: int):
        import uvicorn

        self.server = uvicorn.Server(uvicorn.Config(app, host=host, port=port, log_config=None))
        self.error = ""
        self.thread = threading.Thread(target=self._run, name="jarvis-core", daemon=True)

    def _run(self) -> None:
        try:
            self.server.run()
        except BaseException as exc:  # noqa: BLE001 - o uvicorn sai com SystemExit quando não consegue a porta
            self.error = self.error or f"{type(exc).__name__}: {exc}"
            log.exception("O núcleo parou: %s", exc)

    def start(self) -> None:
        self.thread.start()

    def stop(self, timeout: float = 5.0) -> None:
        self.server.should_exit = True
        self.thread.join(timeout)


def port_free(host: str, port: int) -> tuple[bool, str]:
    """A porta pode ser usada? (o Windows reserva faixas de portas para Hyper-V/WSL; outro programa pode estar nela)"""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        try:
            s.bind((host, port))
        except OSError as exc:
            return False, str(exc)
    return True, ""


def choose_port(host: str, preferred: int, tries: int = 20, free=port_free) -> tuple[int, list[str]]:
    """Usa a porta preferida; se estiver ocupada/reservada, a próxima livre. Devolve também os motivos."""
    reasons = []
    for port in range(preferred, preferred + tries):
        ok, why = free(host, port)
        if ok:
            return port, reasons
        reasons.append(f"porta {port}: {why}")
    raise OSError("Nenhuma porta livre entre %d e %d (%s)" % (preferred, preferred + tries - 1, "; ".join(reasons[:3])))


def start_agent_thread(root: Path, core_url: str | None = None) -> threading.Thread | None:
    creds = root / "CONFIG" / "pc_device.json"
    if not creds.is_file():
        log.info("PC ainda não pareado: o agente não foi iniciado.")
        return None
    from jarvis_windows.agent import AgentConfig, DeviceAgent

    data = json.loads(creds.read_text(encoding="utf-8"))
    agent = DeviceAgent(data["device_id"], data["token"], AgentConfig.load(root / "CONFIG" / "pc_agent.toml"))
    url = core_url or data["core_url"]   # o núcleo pode ter mudado de porta
    thread = threading.Thread(target=lambda: asyncio.run(agent.run(url, data["token"])),
                              name="jarvis-agent", daemon=True)
    thread.start()
    return thread


def show_message(title: str, text: str) -> None:
    if sys.platform == "win32":
        ctypes.windll.user32.MessageBoxW(0, text, title, 0x10)
    else:
        print(f"{title}: {text}", file=sys.stderr)


def pair_this_pc(base: str, token: str, code: str, root: Path = ROOT) -> None:
    """Pareia este PC usando o código gerado pela própria janela e liga o agente."""
    from jarvis_windows.__main__ import do_pair
    from jarvis_windows.gui import ClientError

    try:
        do_pair(base, code, "PC", root / "CONFIG", force=True)
    except SystemExit as exc:
        raise ClientError(str(exc)) from None
    start_agent_thread(root, base)


def ensure_pc_paired(base: str, token: str, root: Path = ROOT) -> bool:
    """Primeira abertura: pareia este PC sozinho (o programa já tem a chave de administrador)."""
    if (root / "CONFIG" / "pc_device.json").is_file():
        return False
    from jarvis_windows.gui import CoreClient

    code = CoreClient(base, token).pairing()["code"]
    pair_this_pc(base, token, code, root)
    log.info("Este PC foi pareado automaticamente.")
    return True


def main() -> int:
    (ROOT / "LOGS").mkdir(exist_ok=True)
    handlers = [logging.FileHandler(ROOT / "LOGS" / "desktop.log", encoding="utf-8")]
    if sys.stderr is not None:   # aberto pelo cmd: mostra o que acontece também na tela
        handlers.append(logging.StreamHandler(sys.stderr))
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s", handlers=handlers)
    log.info("Sexta-Feira iniciando (Python %s, %s).", sys.version.split()[0], ROOT)
    from jarvis_core.app import create_app
    from jarvis_core.config import Settings
    from jarvis_windows import desktop_qt, gui, voice
    from jarvis_windows.voice_bridge import VoiceBridge

    settings = Settings.load(ROOT)
    base = f"http://{settings.host}:{settings.port}"
    bridge = VoiceBridge(gui.CoreClient(base, settings.admin_token),
                         lambda on_event, verifier=None, mic=None: voice.build_listener(ROOT / "VOICE" / "model", on_event, device=mic or None, verifier=verifier))
    core = None
    if core_is_up(base):
        log.info("Núcleo já estava rodando em %s; reaproveitado.", base)
    else:
        try:
            port, reasons = choose_port(settings.host, settings.port)
        except OSError as exc:
            show_message("Sexta-Feira", f"O núcleo não conseguiu uma porta de rede neste PC.\n\n{exc}")
            return 1
        for r in reasons:
            log.warning("Porta indisponível, tentando a próxima: %s", r)
        if port != settings.port:
            settings.port = port
            base = f"http://{settings.host}:{port}"
            bridge.client = gui.CoreClient(base, settings.admin_token)
        core = CoreThread(create_app(settings, voice_control=bridge.set, voice_enroll=bridge.enroll, voice_mics=voice.list_mics), settings.host, settings.port)
        core.start()
        if not wait_for_core(base, 25):
            why = core.error or "o núcleo não respondeu a tempo"
            show_message("Sexta-Feira", f"O núcleo não iniciou em {base}.\n\nMotivo: {why}\n\n"
                                        "Detalhes em LOGS\\desktop.log.")
            return 1
        log.info("Núcleo no ar em %s.", base)
    try:
        if ensure_pc_paired(base, settings.admin_token):
            pass  # pair_this_pc já iniciou o agente
        else:
            start_agent_thread(ROOT, base)
    except Exception as exc:  # noqa: BLE001 - o programa abre mesmo sem o agente
        log.warning("Não consegui parear/iniciar o agente do PC: %s", exc)
    qt_ok, why = desktop_qt.available()
    try:
        if qt_ok:
            desktop_qt.run(base, settings.admin_token, ROOT / "INTERFACE" / "sexta_feira" / "icon-512.png")
        elif gui.tk is not None:
            log.warning("Interface nova indisponível (%s); usando a janela simples.", why)
            gui.run_window(base, settings.admin_token,
                           pair_this_pc=lambda code: pair_this_pc(base, settings.admin_token, code),
                           voice_factory=lambda on_event, verifier=None, mic=None: voice.build_listener(ROOT / "VOICE" / "model", on_event, device=mic or None, verifier=verifier))
        else:
            show_message("Sexta-Feira", "Faltam os componentes da janela. Rode install.bat de novo.")
            return 1
    except KeyboardInterrupt:
        pass
    finally:
        bridge.set(False)
        if core is not None:
            core.stop()
    return 0


if __name__ == "__main__":
    sys.exit(main())
