"""Ponte entre o núcleo (Python) e a interface (Electron) via WebSocket local."""
from __future__ import annotations

import asyncio
import json
import os
import threading
import time

import websockets

from . import events
from .brain import brain
from .config import config
from .skills import produtividade as prod
from .skills.arquivos import memoria

PORTA = 8765
_clientes: set = set()
_loop: asyncio.AbstractEventLoop | None = None
_ultimo_painel: dict = {}

CONFIG_PUBLICA = ["nome_usuario", "tratamento", "nome_assistente", "personalidade", "cerebro", "modelo_ollama",
                  "modelo_nuvem", "voz", "estilo_voz", "velocidade_voz", "voz_ativa", "sempre_ouvindo", "atalho_falar", "microfone",
                  "modo_so_executar", "cidade", "chave_pix", "permissoes", "player_musica", "whisper_modelo"]


def _broadcast(payload: dict) -> None:
    if payload.get("evento") == "painel":
        _ultimo_painel.update({k: v for k, v in payload.items() if k != "evento"})
    if not _loop or not _clientes:
        return
    msg = json.dumps(payload, ensure_ascii=False, default=str)
    for ws in list(_clientes):
        asyncio.run_coroutine_threadsafe(_enviar(ws, msg), _loop)


async def _enviar(ws, msg):
    try:
        await ws.send(msg)
    except Exception:
        _clientes.discard(ws)


def _microfones() -> list[str]:
    try:
        from .voz.ouvir import listar_microfones
        return listar_microfones()
    except Exception:
        return []


def _snapshot() -> dict:
    from .voz.tts import ESTILOS, VOZES
    cfg = {k: config.get(k) for k in CONFIG_PUBLICA}
    cfg["chaves_configuradas"] = [k for k, v in (config["chaves_api"] or {}).items() if v]
    return {"evento": "inicio", "config": cfg, "vozes": VOZES, "estilos": {k: v["nome"] for k, v in ESTILOS.items()}, "memoria": memoria.data["fatos"], "microfones": _microfones(),
            "painel": {"timers": prod.timers.data, "tarefas": prod.tarefas.data,
                       "lembretes": [l for l in prod.lembretes.data if not l["feito"]],
                       "agua": prod.agua_hoje(), "notas": prod.notas.data[-20:], **_ultimo_painel}}


def _tratar(msg: dict) -> None:
    tipo = msg.get("tipo")
    if tipo == "texto":
        threading.Thread(target=brain.processar, args=(msg.get("texto", ""),), daemon=True).start()
    elif tipo == "cancelar":
        brain.cancelar()
    elif tipo == "config":
        chave, valor = msg.get("chave"), msg.get("valor")
        if chave == "chave_api":
            chaves = dict(config["chaves_api"] or {})
            chaves[valor["provedor"]] = valor["chave"]
            config["chaves_api"] = chaves
        elif chave in CONFIG_PUBLICA:
            config[chave] = valor
        _broadcast(_snapshot())
    elif tipo == "testar_voz":
        events.say(msg.get("texto") or f"Olá{', ' + config['nome_usuario'] if config['nome_usuario'] else ''}. "
                   f"Eu sou a {config['nome_assistente']}. Às suas ordens.")
    elif tipo == "agua":
        events.say(prod.beber_agua(1))
    elif tipo == "concluir_tarefa":
        for t in prod.tarefas.data:
            if t["id"] == msg.get("id"):
                t["feita"] = not t["feita"]
        prod.tarefas.save()
        prod._sync_ui()
    elif tipo == "apagar_tarefa":
        prod.tarefas.data[:] = [t for t in prod.tarefas.data if t["id"] != msg.get("id")]
        prod.tarefas.save()
        prod._sync_ui()
    elif tipo == "cancelar_timer":
        prod.timers.data[:] = [t for t in prod.timers.data if t["id"] != msg.get("id")]
        prod.timers.save()
        prod._sync_ui()
    elif tipo == "esquecer":
        memoria.data["fatos"] = [f for f in memoria.data["fatos"] if f != msg.get("fato")]
        memoria.save()
        _broadcast(_snapshot())
    elif tipo == "status_pc":
        from .skills.sistema import status_pc
        status_pc()


async def _handler(ws):
    _clientes.add(ws)
    try:
        await ws.send(json.dumps(_snapshot(), ensure_ascii=False, default=str))
        async for raw in ws:
            try:
                _tratar(json.loads(raw))
            except Exception as e:
                await ws.send(json.dumps({"evento": "erro", "texto": str(e)}))
    finally:
        _clientes.discard(ws)


def _app_em_tela_cheia() -> bool:
    """Windows: a janela em foco ocupa o monitor inteiro? (jogo, vídeo, apresentação)"""
    if os.name != "nt":
        return False
    import ctypes
    from ctypes import wintypes
    u = ctypes.windll.user32
    hwnd = u.GetForegroundWindow()
    if not hwnd or hwnd in (u.GetDesktopWindow(), u.GetShellWindow()):
        return False
    classe = ctypes.create_unicode_buffer(64)
    u.GetClassNameW(hwnd, classe, 64)
    if classe.value in ("WorkerW", "Progman", "Shell_TrayWnd"):
        return False
    r = wintypes.RECT()
    u.GetWindowRect(hwnd, ctypes.byref(r))
    mon = u.MonitorFromWindow(hwnd, 2)

    class MONITORINFO(ctypes.Structure):
        _fields_ = [("cbSize", wintypes.DWORD), ("rcMonitor", wintypes.RECT), ("rcWork", wintypes.RECT),
                    ("dwFlags", wintypes.DWORD)]
    mi = MONITORINFO(cbSize=ctypes.sizeof(MONITORINFO))
    u.GetMonitorInfoW(mon, ctypes.byref(mi))
    m = mi.rcMonitor
    return r.left <= m.left and r.top <= m.top and r.right >= m.right and r.bottom >= m.bottom


def _monitor_pc():
    import psutil
    tela_cheia = False
    alerta_mem = 0.0
    while True:
        try:
            bat = psutil.sensors_battery()
            mem = psutil.virtual_memory().percent
            events.emit("painel", pc={"cpu": psutil.cpu_percent(interval=None), "mem": mem,
                                      "bateria": round(bat.percent) if bat else None,
                                      "carregando": bool(bat and bat.power_plugged)})
            if mem > 92 and time.time() - alerta_mem > 1800:
                alerta_mem = time.time()
                events.emit("notificacao", titulo="PC no limite", texto=f"Memória em {mem:.0f}%. Diga 'como está meu PC'.")
            agora = _app_em_tela_cheia()
            if agora != tela_cheia:
                tela_cheia = agora
                events.emit("tela_cheia", ativo=agora)
        except Exception:
            pass
        time.sleep(2)


async def _main():
    global _loop
    _loop = asyncio.get_running_loop()
    events.on("*", _broadcast)
    threading.Thread(target=_monitor_pc, daemon=True).start()
    async with websockets.serve(_handler, "127.0.0.1", PORTA, max_size=2 ** 22):
        print(f"[servidor] ouvindo em ws://127.0.0.1:{PORTA}")
        await asyncio.Future()


def rodar() -> None:
    asyncio.run(_main())
