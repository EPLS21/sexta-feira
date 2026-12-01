"""Interpretador de pedidos: texto em português -> ação do catálogo + dispositivo de destino.

1) Regras determinísticas (rápidas, funcionam sem IA).
2) Se nenhuma regra servir e houver OpenJarvis configurado, a IA sugere a ação.
Em ambos os casos a ação e os parâmetros passam por `jarvis_protocol.validate`, e o dispositivo
precisa declarar suporte à ação. Nada que a IA diga é executado sem essa validação.
"""
from __future__ import annotations

import asyncio
import re
from dataclasses import dataclass, field

from jarvis_ai import AIParseError, AIUnavailable, build_messages, parse_reply
from jarvis_protocol import CATALOG, CORE, ActionError, fold, validate

from . import skills

GROUP_ALIASES = {
    "windows": ("computador", "pc", "notebook", "laptop", "desktop", "maquina"),
    "android": ("celular", "telefone", "smartphone", "android", "fone"),
}
_PREP = r"(?:no|na|nos|nas|do|da|dos|das|para|pra|pro|pelo|pela|em|num|numa)"
_ART = r"(?:(?:meu|minha|o|a|seu|sua)\s+)?"
_WAKE = re.compile(r"^(?:(?:ei|ola|oi|e)\s+)?jarvis\b[\s,:;.!-]*")
_TRAIL = re.compile(r"(?:\s+(?:por favor|pra mim|para mim))?[\s.!?,;:]*$")


@dataclass
class Interpretation:
    action: str | None = None
    params: dict = field(default_factory=dict)
    target: str | None = None
    candidates: list[str] = field(default_factory=list)
    error: str | None = None
    source: str = "regras"


# (regex sobre o texto sem acentos, ação, função que monta os parâmetros)
_RULES: list[tuple[re.Pattern, str, callable]] = []


def _rule(pattern: str, action: str, build=lambda m, cut: {}):
    _RULES.append((re.compile(pattern), action, build))


_ARTS = r"(?:(?:o|a|os|as|meu|minha|meus|minhas)\s+)*"
_rule(rf"^(?:abr\w*|inici\w*|carreg\w*)\s+{_ARTS}projeto(?:\s+(?:chamado\s+|de nome\s+)?(?P<name>.+))?$",
      "open_project", lambda m, cut: {"project": cut("name")})
_rule(rf"^abr\w*\s+{_ARTS}(?:arquivo|documento)\s+(?P<f>.+)$", "open_file", lambda m, cut: {"file": cut("f")})
_rule(rf"^(?:procur\w*|pesquis\w*|busqu\w*|encontr\w*|localiz\w*)\s+(?:(?:por|todos|todas)\s+)?{_ARTS}"
      r"(?:arquivos?|documentos?)\s+(?:(?:sobre|de|do|da|com|chamados?|chamadas?|contendo)\s+)*(?P<q>.+)$",
      "search_files", lambda m, cut: {"query": cut("q")})
_rule(r"^minimiz\w*\s+(?:tudo|todas?(?:\s+as)?(?:\s+janelas?)?)$", "window", lambda m, cut: {"op": "minimize_all"})
_rule(r"^(?:mostr\w*|va para)\s+(?:a\s+)?area de trabalho$", "window", lambda m, cut: {"op": "minimize_all"})
_rule(r"^restaur\w*\s+(?:tudo|todas?(?:\s+as)?(?:\s+janelas?)?)$", "window", lambda m, cut: {"op": "restore_all"})
_rule(r"^(?:alterne|troque|mude)\s+(?:de\s+|a\s+|para\s+(?:a\s+)?)?(?:proxima\s+)?janela$",
      "window", lambda m, cut: {"op": "switch_next"})
_rule(r"^maximiz\w*(?:\s+(?:a\s+)?janela(?:\s+ativa)?)?$", "window", lambda m, cut: {"op": "maximize_active"})
_rule(r"^minimiz\w*(?:\s+(?:a\s+)?janela(?:\s+ativa)?)?$", "window", lambda m, cut: {"op": "minimize_active"})
_rule(r"^(?:feche|fechar|encerre)\s+(?:a\s+)?janela(?:\s+ativa)?$", "close_window")
_rule(r"^(?:fech\w*|encerr\w*)\s+(?:todas|todos|tudo)(?:\s+(?:as|os))?"
      r"(?:\s+(?:janelas?|paginas?|abas?|programas?|aplicativos?|apps?|coisas?))?(?:\s+abert[ao]s)?$",
      "close_all_windows")
_rule(rf"^(?:fech\w*|encerr\w*)\s+{_ARTS}(?:(?:aplicativo|app|programa)\s+(?:do\s+|da\s+)?)?(?P<a>.+)$",
      "close_app", lambda m, cut: {"app": cut("a")})
_rule(r"^(?:bloquei\w*|trav\w*)\s+(?:(?:o|a|meu|minha)\s+)?(?:tela|computador|pc|notebook)$", "lock_screen")
_rule(r"^deslig\w*\s+(?:(?:o|a|meu|minha)\s+)?(?:computador|pc|notebook|maquina)$", "shutdown_pc")
_rule(r"^(?:mand\w*|envi\w*)\s+(?:uma?\s+)?(?:notificacao|aviso|mensagem|alerta)\s*"
      r"(?:com o texto|com a mensagem|dizendo|escrevendo|:)\s*(?P<t>.+)$", "notify", lambda m, cut: {"text": cut("t")})
_rule(r"^notifiqu\w*\s*:?\s*(?P<t>.+)$", "notify", lambda m, cut: {"text": cut("t")})
_rule(r"^avis\w*\s*(?:que\s+|:\s*)?(?P<t>.+)$", "notify", lambda m, cut: {"text": cut("t")})
_rule(r"^(?:fal\w*|diga|dizer|anunci\w*)\s+(?P<t>.+)$", "speak", lambda m, cut: {"text": cut("t")})
_rule(rf"^(?:abr\w*|inici\w*|execut\w*|lanc\w*)\s+{_ARTS}(?:(?:aplicativo|app|programa)\s+(?:do\s+|da\s+)?)?(?P<a>.+)$",
      "open_app", lambda m, cut: {"app": cut("a")})


def device_aliases(device: dict) -> set[str]:
    name = fold(device["name"]).strip()
    aliases = {name} | {fold(a).strip() for a in device.get("aliases", [])}
    first = name.split(" ")[0] if name else ""
    if len(first) >= 3:
        aliases.add(first)
    return {a for a in aliases if a}


def _find_target(folded: str, devices: list[dict]):
    """Procura 'no computador', 'no poco', 'no celular'... Devolve (inicio, fim, ids) ou None."""
    entries: list[tuple[str, list[str]]] = []
    for d in devices:
        entries += [(alias, [d["id"]]) for alias in device_aliases(d)]
    for kind, words in GROUP_ALIASES.items():
        ids = [d["id"] for d in devices if d["kind"] == kind]
        entries += [(w, ids) for w in words]
    entries.sort(key=lambda e: -len(e[0]))
    for alias, ids in entries:
        m = re.search(rf"(?:^|\s)({_PREP}\s+{_ART}{re.escape(alias)})(?=\s|$|[:,;])", folded)
        if m:
            return m.start(1), m.end(1), ids
    return None


def _prepare(text: str):
    orig = " ".join(text.split())
    folded = fold(orig)
    m = _WAKE.match(folded)
    if m:
        orig, folded = orig[m.end():], folded[m.end():]
    m = _TRAIL.search(folded)
    if m:
        orig, folded = orig[:m.start()], folded[:m.start()]
    return orig.strip(), folded.strip()


def resolve_target(action: str, devices: list[dict], explicit: str | None, mentioned: list[str] | None):
    """Escolhe o dispositivo. Devolve (target_id, candidatos, erro)."""
    label = CATALOG[action].label
    if CATALOG[action].platforms == (CORE,):
        return None, [], None   # a própria Sexta-Feira responde
    capable = [d for d in devices if action in d["capabilities"]]
    if explicit:
        dev = next((d for d in devices if d["id"] == explicit), None)
        if dev is None:
            return None, [], "Dispositivo desconhecido."
        if action not in dev["capabilities"]:
            return None, [], f"{dev['name']} não suporta «{label}». Toque em Automático ou escolha outro aparelho."
        return dev["id"], [], None
    pool = capable
    if mentioned is not None:
        if not mentioned:
            return None, [], "Nenhum dispositivo pareado corresponde ao que você pediu."
        pool = [d for d in capable if d["id"] in set(mentioned)]
        if not pool:
            names = ", ".join(d["name"] for d in devices if d["id"] in set(mentioned))
            return None, [], f"{names} não suporta «{label}»."
    if not pool:
        return None, [], f"Nenhum dispositivo pareado suporta «{label}»."
    if len(pool) == 1:
        return pool[0]["id"], [], None
    return None, [d["id"] for d in pool], "Em qual dispositivo? " + ", ".join(d["name"] for d in pool) + "."


class Interpreter:
    def __init__(self, ai_client=None, context=None):
        self.ai = ai_client
        self.context = context   # () -> dict com provedor de música, atalhos ensinados, textos rápidos...

    async def interpret(self, text: str, devices: list[dict], explicit_target: str | None = None) -> Interpretation:
        orig, folded = _prepare(text)
        mentioned: list[str] | None = None
        found = _find_target(folded, devices)
        if found:
            start, end, mentioned = found
            orig = (orig[:start] + orig[end:]).strip()
            folded = (folded[:start] + folded[end:]).strip()
        hit = skills.parse(folded, orig, self.context() if self.context else {})
        if hit:
            action, params = hit
            try:
                params = validate(action, params)
            except ActionError as exc:
                return Interpretation(error=str(exc))
            return self._finish(action, params, devices, explicit_target, mentioned, "regras")
        for pattern, action, build in _RULES:
            m = pattern.match(folded)
            if not m:
                continue
            cut = lambda group, m=m, o=orig: o[m.start(group):m.end(group)].strip() if m.group(group) else ""
            try:
                params = validate(action, build(m, cut))
            except ActionError as exc:
                return Interpretation(error=str(exc))
            return self._finish(action, params, devices, explicit_target, mentioned, "regras")
        return await self._interpret_with_ai(text, devices, explicit_target)

    def _finish(self, action, params, devices, explicit, mentioned, source) -> Interpretation:
        target, candidates, error = resolve_target(action, devices, explicit, mentioned)
        if error:
            return Interpretation(action=action, params=params, candidates=candidates, error=error, source=source)
        return Interpretation(action=action, params=params, target=target, source=source)

    async def _interpret_with_ai(self, text: str, devices: list[dict], explicit: str | None) -> Interpretation:
        hint = "Não entendi o pedido. Exemplo: «abra meu projeto no computador»."
        if self.ai is None:
            return Interpretation(error=hint)
        try:
            raw = await asyncio.to_thread(self.ai.chat, build_messages(text, devices))
            data = parse_reply(raw)
        except AIUnavailable:
            return Interpretation(error=hint + " A IA local (OpenJarvis) não respondeu.")
        except AIParseError:
            return Interpretation(error=hint)
        action = data.get("action")
        if not action:
            return Interpretation(error=hint)
        try:
            params = validate(action, data.get("params"))
        except ActionError as exc:
            return Interpretation(error=f"A IA sugeriu um comando inválido e ele foi bloqueado: {exc}", source="ia")
        suggested = data.get("target") if isinstance(data.get("target"), str) else None
        if suggested and not any(d["id"] == suggested for d in devices):
            if CATALOG[action].sensitive and not explicit:
                # Não "corrige" em silêncio: com ação sensível, um alvo inexistente não vira o único
                # dispositivo compatível. O usuário escolhe.
                return Interpretation(action=action, params=params, source="ia", error=(
                    "A IA indicou um dispositivo que não existe. Escolha em qual dispositivo executar."))
            suggested = None
        return self._finish(action, params, devices, explicit or suggested, None, "ia")
