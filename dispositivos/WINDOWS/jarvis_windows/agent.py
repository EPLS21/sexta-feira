"""Agente do PC: conecta ao Core e executa SOMENTE ações do catálogo, depois de verificar:

1. assinatura HMAC do comando (autenticidade e integridade);
2. validade (expires_at) e repetição (o mesmo id nunca é executado duas vezes);
3. ação presente no catálogo e declarada por este agente;
4. parâmetros válidos e resolvidos contra listas locais (projetos, aplicativos, pastas permitidas).

O resultado devolvido ao Core é o resultado REAL da operação, inclusive falhas.
"""
from __future__ import annotations

import logging
import os
import asyncio
import re
import time
import tomllib
from collections import OrderedDict
from dataclasses import dataclass, field
from pathlib import Path

from jarvis_protocol import CATALOG, ActionError, command_sig_fields, fold, validate
from jarvis_protocol.client import serve_forever
from jarvis_security import signing_key_from_token, verify

from . import __version__
from .backend import BackendError, WindowsBackend

log = logging.getLogger("jarvis.agent")

BLOCKED_EXTENSIONS = {".exe", ".bat", ".cmd", ".com", ".msi", ".ps1", ".vbs", ".vbe", ".js", ".jse", ".wsf",
                      ".scr", ".lnk", ".reg", ".hta", ".jar", ".dll", ".cpl", ".pif", ".msc"}
SKIP_DIRS = {"node_modules", "$recycle.bin", "system volume information", "appdata", "windows", "program files",
             "program files (x86)", "__pycache__"}
DEFAULT_APPS = {
    "bloco de notas": ["notepad.exe"], "notepad": ["notepad.exe"], "notas": ["notepad.exe"],
    "calculadora": ["calc.exe"],
    "explorador": ["explorer.exe"], "explorer": ["explorer.exe"], "explorador de arquivos": ["explorer.exe"],
    "gerenciador de arquivos": ["explorer.exe"], "arquivos": ["explorer.exe"], "windows explorer": ["explorer.exe"],
    "paint": ["mspaint.exe"],
    "configuracoes": ["explorer.exe", "ms-settings:"], "configuracoes do windows": ["explorer.exe", "ms-settings:"],
    "gerenciador de tarefas": ["taskmgr.exe"],
}
# programas que abrem com um nome e rodam com outro (para "feche a calculadora" achar a janela)
PROCESS_ALIASES = {"calc.exe": ["calculatorapp.exe", "calc.exe"], "mspaint.exe": ["mspaint.exe", "paintapp.exe"],
                   "explorer.exe": ["explorer.exe"]}
_FILLER = re.compile(r"^(?:(?:o|a|os|as|meu|minha|aplicativo|app|programa|do|da|de)\s+)+")


def match_app(name: str, apps: dict[str, list[str]]) -> tuple[str, list[str]] | None:
    """Acha o app na lista permitida aceitando variações ('o explorador de arquivos', 'Bloco de Notas')."""
    key = _FILLER.sub("", fold(name)).strip()
    if key in apps:
        return key, apps[key]
    hits = [k for k in apps if k in key or key in k]
    targets = {tuple(apps[k]) for k in hits}
    if len(targets) == 1:  # vários nomes, mas todos levam ao mesmo programa
        k = hits[0]
        return k, apps[k]
    return None


_NOT_APPS = ("desinstal", "uninstall", "remover", "readme", "leia-me", "ajuda", "help", "manual", "site da web",
             "website", "documenta", "release notes", "notas da vers")


# Terminais e ferramentas de sistema não abrem por comando remoto (mesmo sem argumentos).
_BLOCKED = ("prompt de comando", "command prompt", "powershell", "terminal", "editor do registro",
            "registry editor", "regedit", "cmd")


def is_blocked_app(app_name: str, app_id: str = "") -> bool:
    f = f"{fold(app_name)} {fold(app_id)}"
    return any(b in f for b in _BLOCKED)


def match_installed(name: str, apps: list[tuple[str, str]]) -> tuple[str, str] | None:
    """Escolhe, entre os apps do menu Iniciar, o que melhor corresponde ao nome pedido."""
    key = _FILLER.sub("", fold(name)).strip()
    if not key:
        return None
    best, best_score = None, 0
    for app_name, app_id in apps:
        f = fold(app_name)
        if any(bad in f for bad in _NOT_APPS):
            continue
        words = f.split()
        if f == key:
            score = 100
        elif f.startswith(key + " ") or f.startswith(key):
            score = 80 - len(f) / 100
        elif key in words or (" " in key and key in f):
            score = 60 - len(f) / 100
        elif all(w in words for w in key.split()):
            score = 40 - len(f) / 100
        else:
            continue
        if score > best_score:
            best, best_score = (app_name, app_id), score
    return best


_HTTPS = re.compile(r"^https://[A-Za-z0-9.-]+(?::\d{1,5})?(?:/[^\s\x00-\x1f\"<>`]*)?$")
SHUTDOWN_DELAY = 60


def _cap(text: str) -> str:
    return text[:1].upper() + text[1:]


class AgentError(Exception):
    """Falha esperada de uma ação (o texto é mostrado ao usuário)."""


@dataclass
class AgentConfig:
    projects: dict[str, str] = field(default_factory=dict)
    editor: list[str] = field(default_factory=list)
    apps: dict[str, list[str]] = field(default_factory=lambda: dict(DEFAULT_APPS))
    search_roots: list[str] = field(default_factory=list)
    skew_tolerance: float = 300.0

    @classmethod
    def load(cls, path: Path | None) -> "AgentConfig":
        cfg = cls()
        data = {}
        if path and Path(path).is_file():
            with open(path, "rb") as fh:
                data = tomllib.load(fh)
        cfg.projects = {fold(k): os.path.expandvars(os.path.expanduser(v))
                        for k, v in data.get("projects", {}).items()}
        cfg.editor = list(data.get("editor", {}).get("command", []))
        for name, argv in data.get("apps", {}).items():
            if isinstance(argv, list) and argv and all(isinstance(a, str) for a in argv):
                cfg.apps[fold(name)] = argv
        roots = data.get("search", {}).get("roots") or [str(Path.home() / d) for d in ("Documents", "Desktop")]
        cfg.search_roots = [os.path.expandvars(os.path.expanduser(r)) for r in roots]
        cfg.skew_tolerance = float(data.get("security", {}).get("clock_skew_seconds", cfg.skew_tolerance))
        return cfg


def _inside(path: str, roots: list[str]) -> bool:
    real = os.path.realpath(path)
    for root in roots:
        base = os.path.realpath(root)
        try:
            if os.path.commonpath([real, base]) == base:
                return True
        except ValueError:  # unidades diferentes
            continue
    return False


class DeviceAgent:
    def __init__(self, device_id: str, token: str, config: AgentConfig, backend=None, clock=time.time):
        self.device_id = device_id
        self._key = signing_key_from_token(token)
        self.config = config
        self.backend = backend or WindowsBackend()
        self.clock = clock
        self.halted = False
        self._results: OrderedDict[str, dict] = OrderedDict()
        self._handlers = {
            "open_project": self._open_project, "open_app": self._open_app, "search_files": self._search_files,
            "open_file": self._open_file, "window": self._window, "close_window": self._close_window,
            "close_all_windows": self._close_all_windows, "close_app": self._close_app,
            "lock_screen": self._lock_screen, "shutdown_pc": self._shutdown_pc, "notify": self._notify,
            "speak": self._speak, "volume": self._volume, "media": self._media, "open_url": self._open_url,
            "open_folder": self._open_folder, "copy_text": self._copy_text, "gen_password": self._gen_password,
            "pc_status": self._pc_status, "sleep_pc": self._sleep_pc,
        }
        self.capabilities = sorted(a for a in self._handlers if "windows" in CATALOG[a].platforms)
        self._macs: list[str] | None = None
        self._apps_cache: list[tuple[str, str]] | None = None
        self._apps_at = 0.0
        self.voice, self.rate = "", 0   # voz escolhida nos Ajustes (chega do Core)

    # ---------------------------------------------------------------- mensagens
    def hello(self) -> dict:
        msg = {"type": "hello", "capabilities": self.capabilities, "version": __version__}
        macs = self._wake_macs()
        if macs:
            msg["wake_macs"] = macs  # para os celulares conseguirem ligar este PC depois
        return msg

    def heartbeat_extra(self) -> dict:
        """Uso do PC junto com o batimento (widget "Uso do PC" do painel)."""
        try:
            st = self.backend.pc_status()
        except Exception:  # noqa: BLE001
            return {}
        return {"stats": {k: st[k] for k in ("cpu", "mem", "mem_total_gb", "mem_used_gb", "disk", "battery") if k in st}}

    def _wake_macs(self) -> list[str]:
        if self._macs is None:
            try:
                self._macs = list(getattr(self.backend, "wake_macs", lambda: [])())
            except Exception as exc:  # noqa: BLE001 - sem MAC só não dá para ligar à distância
                log.info("Não consegui ler o MAC da placa de rede: %s", exc)
                self._macs = []
        return self._macs

    def handle_message(self, msg: dict) -> list[dict]:
        kind = msg.get("type")
        if kind == "halt":
            self.halted = True
            log.warning("Modo de emergência: execução suspensa.")
        elif kind == "resume":
            self.halted = False
        elif kind == "welcome":
            self.halted = bool(msg.get("panic"))
        elif kind == "settings":
            v, r = msg.get("voice"), msg.get("rate")
            self.voice = v[:80] if isinstance(v, str) else ""
            self.rate = r if isinstance(r, int) and not isinstance(r, bool) and -5 <= r <= 5 else 0
        elif kind == "command":
            return self.handle_command(msg)
        return []

    def _remember(self, cid: str, result: dict) -> dict:
        self._results[cid] = result
        while len(self._results) > 500:
            self._results.popitem(last=False)
        return result

    def _fail(self, cid: str, detail: str) -> list[dict]:
        return [{"type": "result", "id": cid, "ok": False, "detail": detail}]

    def handle_command(self, msg: dict) -> list[dict]:
        cid = msg.get("id")
        if not isinstance(cid, str) or not cid:
            return []
        if cid in self._results:  # reenvio do Core (ex.: reconexão): não executa de novo
            return [self._results[cid]]
        if self.halted:
            return self._fail(cid, "O agente está em modo de emergência e não executa comandos.")
        action, params = msg.get("action"), msg.get("params")
        issued, expires = msg.get("issued_at"), msg.get("expires_at")
        if not isinstance(action, str) or not isinstance(params, dict) \
                or not isinstance(issued, (int, float)) or not isinstance(expires, (int, float)):
            return self._fail(cid, "Comando malformado.")
        fields = command_sig_fields(cid, self.device_id, action, params, issued, expires)
        if not verify(self._key, fields, msg.get("sig", "")):
            log.warning("Comando %s com assinatura inválida foi recusado.", cid)
            return self._fail(cid, "Assinatura do comando inválida. Nada foi executado.")
        if self.clock() > expires + self.config.skew_tolerance:
            return self._fail(cid, "Comando expirado. Nada foi executado.")
        if action not in self._handlers or action not in self.capabilities:
            return self._fail(cid, f"Ação «{action}» não é suportada por este PC.")
        try:
            clean = validate(action, params)
        except ActionError as exc:
            return self._fail(cid, f"Parâmetros recusados: {exc}")
        replies = [{"type": "ack", "id": cid}]
        try:
            detail = self._handlers[action](**clean)
            result = {"type": "result", "id": cid, "ok": True, "detail": detail}
        except (AgentError, BackendError) as exc:
            result = {"type": "result", "id": cid, "ok": False, "detail": str(exc)}
        except Exception as exc:  # noqa: BLE001 - nunca derrubar o agente por uma ação
            log.exception("Erro inesperado em %s", action)
            result = {"type": "result", "id": cid, "ok": False, "detail": f"Erro interno ({type(exc).__name__})."}
        replies.append(self._remember(cid, result))
        return replies

    # ------------------------------------------------------------------ ações
    def _open_project(self, project: str = "default") -> str:
        key = fold(project)
        path = self.config.projects.get(key)
        if path is None:
            if not self.config.projects:
                raise AgentError("Nenhum projeto configurado. Edite CONFIG/pc_agent.toml, seção [projects].")
            raise AgentError(f"Projeto «{project}» não está configurado. Disponíveis: "
                             + ", ".join(sorted(self.config.projects)) + ".")
        if not os.path.isdir(path):
            raise AgentError(f"A pasta do projeto «{project}» não existe: {path}")
        if self.config.editor:
            note = self.backend.launch([*self.config.editor, path])
            return f"Editor iniciado com o projeto «{project}» ({note}). A janela não é verificada."
        self.backend.open_path(path)
        return f"Abertura da pasta do projeto «{project}» solicitada ao Windows: {path} (a janela não é verificada)."

    def _installed(self) -> list[tuple[str, str]]:
        """Apps do menu Iniciar (guardados por 5 min; atualiza na hora se o pedido não for achado)."""
        if self._apps_cache is None or time.monotonic() - self._apps_at > 300:
            self._apps_cache = list(self.backend.installed_apps())
            self._apps_at = time.monotonic()
        return self._apps_cache

    def _open_app(self, app: str) -> str:
        found = match_app(app, self.config.apps)
        if found is not None:
            return f"Aplicativo «{app}» iniciado: {self.backend.launch(list(found[1]))}."
        # qualquer app instalado no PC, pelo nome que aparece no menu Iniciar (sem caminho nem argumentos)
        if is_blocked_app(app):
            raise AgentError(f"«{app}» não pode ser aberto por comando remoto, por segurança.")
        try:
            hit = match_installed(app, self._installed())
            if hit is None and time.monotonic() - self._apps_at > 10:
                self._apps_cache = None
                hit = match_installed(app, self._installed())
        except BackendError as exc:
            raise AgentError(str(exc)) from None
        if hit is None:
            raise AgentError(f"Não encontrei «{app}» instalado no PC. Diga o nome como aparece no menu Iniciar.")
        if is_blocked_app(hit[0], hit[1]):
            raise AgentError(f"«{hit[0]}» não pode ser aberto por comando remoto, por segurança.")
        self.backend.launch_installed(hit[1])
        return f"Abrindo «{hit[0]}»."

    def _close_app(self, app: str) -> str:
        found = match_app(app, self.config.apps)
        if found is not None:
            exe = os.path.basename(found[1][0]).lower()
            if found[1][1:] and exe == "explorer.exe":
                raise AgentError(f"«{app}» não pode ser fechado por comando.")
            names = PROCESS_ALIASES.get(exe, [exe])
        else:  # fechar é seguro (o programa ainda pergunta se quer salvar): aceita o nome do programa, ex.: "brave"
            simple = re.sub(r"[^a-z0-9]", "", _FILLER.sub("", fold(app)))
            if not simple:
                raise AgentError("Diga qual aplicativo fechar.")
            names = [simple + ".exe"]
            try:  # app do menu Iniciar cujo AppID aponta para um .exe (ex.: ...\\Spotify.exe)
                hit = match_installed(app, self._installed())
            except BackendError:
                hit = None
            if hit and hit[1].lower().endswith(".exe"):
                names.append(re.split(r"[\\/]", hit[1])[-1].lower())
        closed = self.backend.close_windows(names)
        if not closed:
            raise AgentError(f"Nenhuma janela de «{app}» está aberta.")
        return f"Pedido de fechamento enviado a {len(closed)} janela(s) de «{app}»: " + ", ".join(closed[:6]) + "."

    # ---------------------------------------------------------------- funções do dia a dia
    def _volume(self, op: str, level: str = "") -> str:
        lvl = None
        if op == "set":
            if not level.isdigit():
                raise AgentError("Diga o volume de 0 a 100.")
            lvl = int(level)
        return _cap(self.backend.volume(op, lvl)) + "."

    def _media(self, op: str) -> str:
        return _cap(self.backend.media(op)) + "."

    def _open_url(self, url: str, title: str = "site") -> str:
        # só páginas web (https), nunca arquivos, programas ou outros protocolos
        if not _HTTPS.match(url):
            raise AgentError("Endereço inválido: só abro sites https.")
        self.backend.open_url(url)
        return f"Abrindo {title}."

    def _open_folder(self, path: str, name: str = "pasta") -> str:
        p = Path(path)
        if not p.is_absolute() or not p.is_dir():
            raise AgentError(f"A pasta «{name}» não existe mais neste PC.")
        self.backend.open_folder(str(p))
        return f"Pasta «{name}» aberta."

    def _copy_text(self, text: str, name: str = "texto") -> str:
        self.backend.set_clipboard(text)
        return f"«{name}» copiado. É só colar (Ctrl+V)."

    def _gen_password(self, length: str = "16") -> str:
        import secrets
        import string
        n = int(length) if length.isdigit() else 16
        if not 8 <= n <= 64:
            raise AgentError("A senha pode ter de 8 a 64 caracteres.")
        alphabet = string.ascii_letters + string.digits + "!@#$%&*-_=+?"
        while True:
            pwd = "".join(secrets.choice(alphabet) for _ in range(n))
            if (any(c.islower() for c in pwd) and any(c.isupper() for c in pwd) and any(c.isdigit() for c in pwd)
                    and any(not c.isalnum() for c in pwd)):
                break
        self.backend.set_clipboard(pwd)
        return f"Senha forte de {n} caracteres copiada. Não vou falar em voz alta: cole onde precisar."

    def _pc_status(self) -> str:
        st = self.backend.pc_status()
        parts = [f"processador em {st['cpu']}%",
                 f"memória em {st['mem']}% ({st['mem_used_gb']} de {st['mem_total_gb']} GB)",
                 f"disco {st['disk']}% cheio ({st['disk_free_gb']} GB livres)"]
        if st.get("battery") is not None:
            parts.append(f"bateria em {st['battery']}%" + (" carregando" if st.get("charging") else ""))
        tips = []
        if st["cpu"] >= 85:
            tips.append("o processador está bem ocupado; veja no Gerenciador de Tarefas o que está pesando")
        if st["mem"] >= 85:
            tips.append("a memória está quase cheia; fechar abas e programas ajuda")
        if st["disk"] >= 90:
            tips.append("o disco está quase cheio")
        msg = "Seu PC: " + ", ".join(parts) + f". Ligado há {st['uptime_h']} h."
        return msg + (" Dica: " + "; ".join(tips) + "." if tips else " Tudo tranquilo.")

    def _sleep_pc(self) -> str:
        return _cap(self.backend.sleep_pc()) + ". Para acordar, use “Ligar o PC” no celular."

    def _close_all_windows(self) -> str:
        closed = self.backend.close_windows(None)
        if not closed:
            return "Nenhuma janela aberta para fechar."
        more = f" e mais {len(closed) - 8}" if len(closed) > 8 else ""
        return (f"Pedido de fechamento enviado a {len(closed)} janela(s): " + ", ".join(closed[:8]) + more
                + ". Programas com algo não salvo vão perguntar antes de fechar.")

    def _find(self, query: str, limit: int = 20, budget: float = 5.0) -> list[str]:
        tokens = [t for t in fold(query).split() if t]
        found: list[str] = []
        deadline = time.monotonic() + budget
        for root in self.config.search_roots:
            for dirpath, dirnames, filenames in os.walk(root):
                dirnames[:] = [d for d in dirnames if not d.startswith(".") and d.lower() not in SKIP_DIRS]
                for name in filenames:
                    low = fold(name)
                    if all(t in low for t in tokens):
                        found.append(os.path.join(dirpath, name))
                        if len(found) >= limit:
                            return found
                if time.monotonic() > deadline:
                    return found
        return found

    def _search_files(self, query: str) -> str:
        found = self._find(query)
        if not found:
            return f"Nenhum arquivo encontrado para «{query}» nas pastas permitidas."
        return f"{len(found)} arquivo(s) para «{query}»:\n" + "\n".join(found)

    def _open_file(self, file: str) -> str:
        if os.path.isabs(file):
            path = file
            if not _inside(path, self.config.search_roots):
                raise AgentError("Esse caminho está fora das pastas permitidas.")
            if not os.path.isfile(path):
                raise AgentError("Arquivo não encontrado.")
        else:
            matches = self._find(file, limit=6)
            if not matches:
                raise AgentError(f"Nenhum arquivo encontrado para «{file}».")
            if len(matches) > 1:
                raise AgentError(f"{len(matches)} arquivos combinam com «{file}»; seja mais específico:\n"
                                 + "\n".join(matches))
            path = matches[0]
        if os.path.splitext(path)[1].lower() in BLOCKED_EXTENSIONS:
            raise AgentError("Arquivos executáveis ou de script não são abertos por comando remoto.")
        self.backend.open_path(path)
        return f"Abertura do arquivo solicitada ao Windows: {path}"

    def _window(self, op: str) -> str:
        return _cap(self.backend.window(op)) + "."

    def _close_window(self) -> str:
        return _cap(self.backend.close_active_window()) + "."

    def _lock_screen(self) -> str:
        return _cap(self.backend.lock()) + "."

    def _shutdown_pc(self) -> str:
        return _cap(self.backend.shutdown(SHUTDOWN_DELAY)) + "."

    def _notify(self, text: str) -> str:
        return _cap(self.backend.notify("JARVIS", text)) + "."

    def _speak(self, text: str) -> str:
        if self.voice or self.rate:
            return _cap(self.backend.speak(text, voice=self.voice, rate=self.rate * 2)) + "."
        return _cap(self.backend.speak(text)) + "."

    # -------------------------------------------------------------- conexão real
    async def run(self, core_url: str, token: str) -> None:
        """Conecta ao Core com reconexão automática (laço compartilhado em jarvis_protocol.client)."""
        await asyncio.to_thread(self._wake_macs)  # PowerShell leva ~1 s: fora do laço de eventos
        await serve_forever(self, core_url, token)
