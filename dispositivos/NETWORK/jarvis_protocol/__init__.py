"""Protocolo compartilhado entre o Core e os dispositivos.

O catálogo de ações é a ÚNICA lista de coisas que o JARVIS pode pedir a um dispositivo.
Nada fora dele é aceito, e os parâmetros são validados estritamente. Texto livre vindo da rede
(ou de uma IA) nunca vira comando de shell.

Mensagens (JSON sobre WebSocket):
  dispositivo -> core:  hello{capabilities,version} | ping | ack{id} | result{id,ok,detail}
  core -> dispositivo:  welcome{device_id} | pong | command{id,action,params,issued_at,expires_at,sig}
                        | halt{reason} | resume
"""
from __future__ import annotations

import unicodedata
from dataclasses import dataclass


def fold(text: str) -> str:
    """Minúsculas e sem acentos, preservando o comprimento (1 caractere -> 1 caractere)."""
    out = []
    for ch in text:
        base = "".join(c for c in unicodedata.normalize("NFD", ch) if not unicodedata.combining(c))
        out.append(base[:1].lower() if base else ch)
    return "".join(out)


class ActionError(ValueError):
    """Ação ou parâmetros inválidos."""


class Status:
    PENDING_CONFIRMATION = "pending_confirmation"
    QUEUED = "queued"
    SENT = "sent"
    ACKED = "acked"
    DONE = "done"
    FAILED = "failed"
    REJECTED = "rejected"
    CANCELLED = "cancelled"
    EXPIRED = "expired"

    OPEN = (PENDING_CONFIRMATION, QUEUED, SENT, ACKED)
    TERMINAL = (DONE, FAILED, REJECTED, CANCELLED, EXPIRED)


KINDS = ("windows", "android")
WINDOW_OPS = ("minimize_all", "restore_all", "switch_next", "maximize_active", "minimize_active")


@dataclass(frozen=True)
class Param:
    name: str
    required: bool = True
    max_len: int = 80
    min_len: int = 1
    choices: tuple[str, ...] = ()
    default: str | None = None


@dataclass(frozen=True)
class Action:
    name: str
    label: str
    template: str
    platforms: tuple[str, ...]
    sensitive: bool = False
    params: tuple[Param, ...] = ()


_ACTIONS = (
    Action("open_project", "Abrir projeto", "Abrir projeto «{project}»", ("windows",),
           params=(Param("project", required=False, max_len=40, default="default"),)),
    Action("open_app", "Abrir aplicativo", "Abrir aplicativo «{app}»", ("windows", "android"),
           params=(Param("app", max_len=40),)),
    Action("search_files", "Pesquisar arquivos", "Pesquisar arquivos por «{query}»", ("windows",),
           params=(Param("query", min_len=2, max_len=80),)),
    Action("open_file", "Abrir arquivo", "Abrir arquivo «{file}»", ("windows",),
           params=(Param("file", max_len=200),)),
    Action("window", "Controlar janelas", "Janelas: {op}", ("windows",),
           params=(Param("op", choices=WINDOW_OPS),)),
    Action("close_window", "Fechar janela ativa", "Fechar a janela ativa", ("windows",), sensitive=True),
    Action("close_all_windows", "Fechar todas as janelas", "Fechar todas as janelas do computador", ("windows",),
           sensitive=True),
    Action("close_app", "Fechar aplicativo", "Fechar «{app}»", ("windows",), params=(Param("app", max_len=40),)),
    Action("lock_screen", "Bloquear tela", "Bloquear a tela", ("windows",)),
    Action("shutdown_pc", "Desligar computador", "Desligar o computador", ("windows",), sensitive=True),
    Action("notify", "Enviar notificação", "Notificar: {text}", ("windows", "android"),
           params=(Param("text", max_len=200),)),
    Action("speak", "Falar em voz alta", "Falar: {text}", ("windows", "android"),
           params=(Param("text", max_len=300),)),
)

CATALOG: dict[str, Action] = {a.name: a for a in _ACTIONS}


def _clean_text(name: str, value: object, spec: Param) -> str:
    if not isinstance(value, str):
        raise ActionError(f"Parâmetro '{name}' deve ser texto.")
    value = value.strip()
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in value):
        raise ActionError(f"Parâmetro '{name}' contém caracteres de controle.")
    if len(value) < spec.min_len:
        raise ActionError(f"Parâmetro '{name}' é obrigatório.")
    if len(value) > spec.max_len:
        raise ActionError(f"Parâmetro '{name}' excede {spec.max_len} caracteres.")
    if spec.choices and value not in spec.choices:
        raise ActionError(f"Valor inválido para '{name}'.")
    return value


def validate(action: str, params: object) -> dict[str, str]:
    """Valida ação + parâmetros e devolve os parâmetros limpos (com padrões aplicados)."""
    spec = CATALOG.get(action) if isinstance(action, str) else None
    if spec is None:
        raise ActionError("Ação desconhecida.")
    if params is None:
        params = {}
    if not isinstance(params, dict):
        raise ActionError("Parâmetros devem ser um objeto.")
    allowed = {p.name for p in spec.params}
    extra = set(params) - allowed
    if extra:
        raise ActionError(f"Parâmetros não permitidos: {', '.join(sorted(map(str, extra)))}.")
    cleaned: dict[str, str] = {}
    for p in spec.params:
        raw = params.get(p.name)
        if raw is None or (isinstance(raw, str) and not raw.strip()):
            if p.default is not None:
                cleaned[p.name] = p.default
                continue
            if p.required:
                raise ActionError(f"Parâmetro '{p.name}' é obrigatório.")
            continue
        cleaned[p.name] = _clean_text(p.name, raw, p)
    return cleaned


def summarize(action: str | None, params: dict | None) -> str:
    spec = CATALOG.get(action or "")
    if spec is None:
        return "—"
    try:
        return spec.template.format(**(params or {}))
    except (KeyError, IndexError):
        return spec.label


def actions_for_kind(kind: str) -> list[str]:
    return [a.name for a in CATALOG.values() if kind in a.platforms]


def filter_capabilities(kind: str, declared: object) -> list[str]:
    """Mantém só ações do catálogo que a plataforma do dispositivo pode ter."""
    if not isinstance(declared, (list, tuple)):
        return []
    return sorted({c for c in declared if isinstance(c, str) and c in CATALOG and kind in CATALOG[c].platforms})


def command_sig_fields(cmd_id: str, device_id: str, action: str, params: dict,
                       issued_at: float, expires_at: float) -> dict:
    """Campos cobertos pela assinatura do comando."""
    return {"id": cmd_id, "device": device_id, "action": action, "params": params,
            "issued_at": round(issued_at, 3), "expires_at": round(expires_at, 3)}
