"""Barramento de eventos simples: liga cérebro, voz, agendador e interface."""
from __future__ import annotations

import threading
from collections import defaultdict
from typing import Any, Callable

_subs: dict[str, list[Callable[[dict], None]]] = defaultdict(list)
_lock = threading.Lock()


def on(event: str, fn: Callable[[dict], None]) -> None:
    with _lock:
        _subs[event].append(fn)


def emit(event: str, **data: Any) -> None:
    payload = {"evento": event, **data}
    with _lock:
        handlers = list(_subs.get(event, [])) + list(_subs.get("*", []))
    for fn in handlers:
        try:
            fn(payload)
        except Exception as e:  # um assinante com erro não derruba os outros
            print(f"[eventos] erro em {event}: {e}")


def say(text: str, **extra: Any) -> None:
    """Pede para a Sexta-feira falar (e mostrar) um texto."""
    emit("falar", texto=text, **extra)


def set_state(state: str) -> None:
    """Estado visual: repouso, ouvindo, pensando, falando."""
    emit("estado", estado=state)
