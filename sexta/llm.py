"""Cérebros de IA: Ollama (local e grátis) ou nuvem com a sua própria chave.

Formato interno de mensagens: estilo OpenAI.
Resposta: {"content": str, "tool_calls": [{"id", "name", "args"}]}
"""
from __future__ import annotations

import json
import uuid

import requests

from .config import config

NUVEM = {
    "groq": ("https://api.groq.com/openai/v1/chat/completions", "llama-3.3-70b-versatile"),
    "gemini": ("https://generativelanguage.googleapis.com/v1beta/openai/chat/completions", "gemini-2.5-flash"),
    "openai": ("https://api.openai.com/v1/chat/completions", "gpt-4.1-mini"),
    "openrouter": ("https://openrouter.ai/api/v1/chat/completions", "meta-llama/llama-3.3-70b-instruct:free"),
}


class LLMErro(Exception):
    pass


def chat(messages: list[dict], tools: list[dict] | None = None) -> dict:
    cerebro = config["cerebro"]
    if cerebro == "ollama":
        return _ollama(messages, tools)
    if cerebro == "anthropic":
        return _anthropic(messages, tools)
    if cerebro in NUVEM:
        return _openai_compat(cerebro, messages, tools)
    raise LLMErro("Modo simples: sem IA conectada.")


def _ollama(messages, tools):
    import ollama
    msgs = []
    sem_pensar = config["modelo_ollama"].startswith("qwen3") and "instruct" not in config["modelo_ollama"]
    for m in messages:
        m = dict(m)
        if sem_pensar and m["role"] == "system":
            m["content"] = m["content"] + "\n/no_think"
        if m.get("tool_calls"):
            m["tool_calls"] = [{"function": {"name": t["name"], "arguments": t["args"]}} for t in m["tool_calls"]]
        if m["role"] == "tool":
            m = {"role": "tool", "content": m["content"], "tool_name": m.get("name", "")}
        msgs.append(m)
    kwargs = {"model": config["modelo_ollama"], "messages": msgs, "tools": tools or None,
              "options": {"temperature": 0.4, "num_ctx": 8192}, "keep_alive": "30m"}
    try:
        r = _ollama_chamar(ollama, kwargs)
    except Exception as e:
        # modelo escolhido não está instalado? usa o primeiro modelo local disponível
        if "not found" in str(e).lower():
            try:
                instalados = [m.model for m in ollama.list().models]
            except Exception:
                instalados = []
            if instalados:
                kwargs["model"] = instalados[0]
                try:
                    r = _ollama_chamar(ollama, kwargs)
                except Exception as e2:
                    raise LLMErro(f"Ollama indisponível: {e2}") from e2
            else:
                raise LLMErro(f"Nenhum modelo instalado. Rode: ollama pull {config['modelo_ollama']}") from e
        else:
            raise LLMErro(f"Ollama indisponível: {e}") from e
    msg = r["message"] if isinstance(r, dict) else r.message
    content = (msg.get("content") if isinstance(msg, dict) else msg.content) or ""
    calls = (msg.get("tool_calls") if isinstance(msg, dict) else msg.tool_calls) or []
    out = []
    for c in calls:
        fn = c["function"] if isinstance(c, dict) else c.function
        name = fn["name"] if isinstance(fn, dict) else fn.name
        args = fn["arguments"] if isinstance(fn, dict) else fn.arguments
        if isinstance(args, str):
            args = json.loads(args or "{}")
        out.append({"id": uuid.uuid4().hex[:8], "name": name, "args": dict(args or {})})
    return {"content": _sem_pensamento(content), "tool_calls": out}


def _ollama_chamar(ollama, kwargs):
    """Pede para não 'pensar' em voz alta; modelos sem esse recurso recusam o parâmetro, então tenta sem."""
    try:
        return ollama.chat(think=False, **kwargs)
    except TypeError:
        return ollama.chat(**kwargs)
    except Exception as e:
        if "think" in str(e).lower():
            return ollama.chat(**kwargs)
        raise


def _sem_pensamento(txt: str) -> str:
    """Remove o raciocínio interno que alguns modelos (Qwen3, DeepSeek) escrevem antes da resposta."""
    import re
    if "</think" in txt:
        txt = re.split(r"</think>?", txt)[-1]
    txt = re.sub(r"<think>.*", "", txt, flags=re.S)
    return txt.strip()


def _chave(nome: str) -> str:
    k = (config["chaves_api"] or {}).get(nome)
    if not k:
        raise LLMErro(f"Falta a chave de API do {nome}. Coloque nas configurações.")
    return k


def _openai_compat(nome, messages, tools):
    url, modelo_padrao = NUVEM[nome]
    msgs = []
    for m in messages:
        m = dict(m)
        if m.get("tool_calls"):
            m["tool_calls"] = [{"id": t["id"], "type": "function",
                                "function": {"name": t["name"], "arguments": json.dumps(t["args"], ensure_ascii=False)}}
                               for t in m["tool_calls"]]
        if m["role"] == "tool":
            m = {"role": "tool", "content": m["content"], "tool_call_id": m["tool_call_id"]}
        msgs.append(m)
    body = {"model": config.get("modelo_nuvem") or modelo_padrao, "messages": msgs, "temperature": 0.4}
    if tools:
        body["tools"] = tools
    r = requests.post(url, json=body, headers={"Authorization": f"Bearer {_chave(nome)}"}, timeout=60)
    if r.status_code != 200:
        raise LLMErro(f"{nome} respondeu {r.status_code}: {r.text[:200]}")
    msg = r.json()["choices"][0]["message"]
    calls = [{"id": c["id"], "name": c["function"]["name"], "args": json.loads(c["function"]["arguments"] or "{}")}
             for c in msg.get("tool_calls") or []]
    return {"content": msg.get("content") or "", "tool_calls": calls}


def _anthropic(messages, tools):
    system = "\n".join(m["content"] for m in messages if m["role"] == "system")
    msgs: list[dict] = []
    for m in messages:
        if m["role"] == "system":
            continue
        if m["role"] == "tool":
            bloco = {"type": "tool_result", "tool_use_id": m["tool_call_id"], "content": m["content"]}
            if msgs and msgs[-1]["role"] == "user" and isinstance(msgs[-1]["content"], list):
                msgs[-1]["content"].append(bloco)
            else:
                msgs.append({"role": "user", "content": [bloco]})
        elif m.get("tool_calls"):
            blocos = ([{"type": "text", "text": m["content"]}] if m.get("content") else []) + [
                {"type": "tool_use", "id": t["id"], "name": t["name"], "input": t["args"]} for t in m["tool_calls"]]
            msgs.append({"role": "assistant", "content": blocos})
        else:
            msgs.append({"role": m["role"], "content": m["content"]})
    body = {"model": config.get("modelo_nuvem") or "claude-haiku-5-5", "max_tokens": 1024, "system": system,
            "messages": msgs}
    if tools:
        body["tools"] = [{"name": t["function"]["name"], "description": t["function"]["description"],
                          "input_schema": t["function"]["parameters"]} for t in tools]
    r = requests.post("https://api.anthropic.com/v1/messages", json=body, timeout=60, headers={
        "x-api-key": _chave("anthropic"), "anthropic-version": "2023-06-01"})
    if r.status_code != 200:
        raise LLMErro(f"Anthropic respondeu {r.status_code}: {r.text[:200]}")
    data = r.json()
    texto = "".join(b.get("text", "") for b in data["content"] if b["type"] == "text")
    calls = [{"id": b["id"], "name": b["name"], "args": b["input"]} for b in data["content"] if b["type"] == "tool_use"]
    return {"content": texto, "tool_calls": calls}
