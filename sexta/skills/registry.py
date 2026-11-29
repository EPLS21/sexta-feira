"""Registro de habilidades. Cada habilidade vira uma ferramenta para a IA."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable


@dataclass
class Skill:
    name: str
    description: str
    func: Callable[..., Any]
    params: dict[str, dict] = field(default_factory=dict)
    required: list[str] = field(default_factory=list)
    permission: str | None = None  # chave em config["permissoes"]
    confirm: Callable[..., str] | None = None  # texto da pergunta de confirmação

    def tool_schema(self) -> dict:
        return {
            "type": "function",
            "function": {
                "name": self.name,
                "description": self.description,
                "parameters": {
                    "type": "object",
                    "properties": self.params,
                    "required": self.required,
                },
            },
        }


SKILLS: dict[str, Skill] = {}


def skill(name: str, description: str, params: dict | None = None,
          required: list[str] | None = None, permission: str | None = None,
          confirm: Callable[..., str] | None = None):
    def deco(fn):
        SKILLS[name] = Skill(name, description, fn, params or {}, required or [], permission, confirm)
        return fn
    return deco


def P(tipo: str, desc: str, **extra) -> dict:
    """Atalho para declarar um parâmetro."""
    return {"type": tipo, "description": desc, **extra}


def run(name: str, args: dict | None = None) -> str:
    sk = SKILLS.get(name)
    if not sk:
        return f"Não conheço a habilidade {name}."
    args = {k: v for k, v in (args or {}).items() if k in sk.params}
    try:
        out = sk.func(**args)
    except TypeError as e:
        return f"Faltou informação para {name}: {e}"
    except Exception as e:
        return f"Deu um problema ao executar {name}: {e}"
    return "" if out is None else str(out)
