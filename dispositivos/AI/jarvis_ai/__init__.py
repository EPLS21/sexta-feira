"""Camada de IA do JARVIS, baseada no OpenJarvis (https://github.com/open-jarvis/OpenJarvis).

O OpenJarvis (Apache-2.0) expõe um servidor compatível com a API da OpenAI (`jarvis serve`,
endpoints /v1/chat/completions e /health). Aqui usamos esse servidor como o "cérebro" que
traduz pedidos em linguagem natural em ações do catálogo. A resposta do modelo NUNCA é
executada diretamente: o Core valida ação e parâmetros contra o catálogo.

Somente biblioteca padrão (urllib), sem dependências extras.
"""
from __future__ import annotations

import json
import re
import urllib.error
import urllib.request

from jarvis_protocol import CATALOG


class AIUnavailable(RuntimeError):
    """Servidor de IA fora do ar, lento ou com resposta inválida."""


class AIParseError(ValueError):
    """A resposta do modelo não contém um JSON utilizável."""


class OpenJarvisClient:
    def __init__(self, base_url: str, model: str, api_key: str | None = None, timeout: float = 15.0):
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.api_key = api_key
        self.timeout = timeout

    def _headers(self) -> dict[str, str]:
        headers = {"Content-Type": "application/json"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        return headers

    def health(self) -> bool:
        req = urllib.request.Request(f"{self.base_url}/health", headers=self._headers())
        try:
            with urllib.request.urlopen(req, timeout=min(self.timeout, 3.0)) as resp:
                return resp.status == 200
        except (urllib.error.URLError, OSError, ValueError):
            return False

    def chat(self, messages: list[dict], temperature: float = 0.0, max_tokens: int = 300) -> str:
        body = json.dumps({
            "model": self.model, "messages": messages, "temperature": temperature,
            "max_tokens": max_tokens, "stream": False,
        }).encode("utf-8")
        req = urllib.request.Request(f"{self.base_url}/v1/chat/completions", data=body,
                                     headers=self._headers(), method="POST")
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                payload = json.loads(resp.read(1_000_000).decode("utf-8"))
            return str(payload["choices"][0]["message"]["content"])
        except (urllib.error.URLError, OSError, ValueError, KeyError, IndexError, TypeError) as exc:
            raise AIUnavailable(f"OpenJarvis indisponível: {exc}") from exc


def _catalog_text() -> str:
    lines = []
    for spec in CATALOG.values():
        params = ", ".join(
            f"{p.name}{'' if p.required else '?'}" + (f" ({'|'.join(p.choices)})" if p.choices else "")
            for p in spec.params) or "sem parâmetros"
        lines.append(f"- {spec.name}: {spec.label} [{params}] (dispositivos: {', '.join(spec.platforms)})")
    return "\n".join(lines)


def build_messages(text: str, devices: list[dict]) -> list[dict]:
    device_lines = "\n".join(f"- id={d['id']} nome={d['name']} tipo={d['kind']}" for d in devices) or "- (nenhum)"
    system = (
        "Você é o roteador de comandos do JARVIS. Converta o pedido do usuário (português do Brasil) "
        "em UMA ação do catálogo abaixo. Responda SOMENTE com um objeto JSON, sem texto extra, no formato "
        '{"action": "<nome ou null>", "params": {...}, "target": "<id do dispositivo ou null>"}. '
        "Se o pedido não corresponder a nenhuma ação, use action null. Nunca invente ações.\n\n"
        f"Ações:\n{_catalog_text()}\n\nDispositivos:\n{device_lines}"
    )
    return [{"role": "system", "content": system}, {"role": "user", "content": text}]


_THINK = re.compile(r"<think>.*?</think>", re.DOTALL | re.IGNORECASE)


def parse_reply(raw: str) -> dict:
    cleaned = _THINK.sub("", raw or "").strip()
    start, end = cleaned.find("{"), cleaned.rfind("}")
    if start < 0 or end <= start:
        raise AIParseError("A resposta da IA não contém JSON.")
    try:
        data = json.loads(cleaned[start:end + 1])
    except json.JSONDecodeError as exc:
        raise AIParseError("JSON inválido na resposta da IA.") from exc
    if not isinstance(data, dict):
        raise AIParseError("A resposta da IA não é um objeto JSON.")
    return data
