"""Controle do PC: apps, música, volume, status, desligar, área de transferência."""
from __future__ import annotations

import os
import platform
import re
import shutil
import subprocess
import tempfile
import threading
import time
import urllib.parse
import webbrowser
from pathlib import Path

import psutil
import requests

from .. import events
from ..config import config
from .registry import P, skill

WINDOWS = os.name == "nt"

# ---------- Teclas de mídia ----------
VK = {"play": 0xB3, "proxima": 0xB0, "anterior": 0xB1, "mudo": 0xAD, "volume_menos": 0xAE, "volume_mais": 0xAF,
      "parar": 0xB2}


def _tecla(vk: int, vezes: int = 1):
    if WINDOWS:
        import ctypes
        for _ in range(vezes):
            ctypes.windll.user32.keybd_event(vk, 0, 0, 0)
            ctypes.windll.user32.keybd_event(vk, 0, 2, 0)
            time.sleep(0.02)
    else:
        mapa = {0xB3: "play-pause", 0xB0: "next", 0xB1: "previous", 0xB2: "stop"}
        if vk in mapa:
            subprocess.run(["playerctl", mapa[vk]], check=False)


# ---------- Controle de mídia direto no player (API de mídia do Windows) ----------
def _sessoes_midia():
    """Players abertos (Spotify, navegador, etc.) via GlobalSystemMediaTransportControls. Windows 10+."""
    import asyncio
    from winrt.windows.media.control import GlobalSystemMediaTransportControlsSessionManager as M

    async def pegar():
        m = await M.request_async()
        return m, list(m.get_sessions())
    return asyncio.run(pegar())


def _escolher_sessao(app: str = ""):
    """Sessão do app pedido; sem pedido, prefere o Spotify, depois a que está tocando, depois a atual."""
    try:
        m, sessoes = _sessoes_midia()
    except Exception:
        return None
    if not sessoes:
        return None
    def nome(s):
        return (s.source_app_user_model_id or "").lower()
    if app:
        for s in sessoes:
            if app.lower() in nome(s):
                return s
        return None
    for s in sessoes:
        if "spotify" in nome(s):
            return s
    for s in sessoes:
        if s.get_playback_info().playback_status == 4:  # tocando
            return s
    return m.get_current_session() or sessoes[0]


def _rodar_async(coro_fn):
    import asyncio
    return asyncio.run(coro_fn())


def _midia_direta(acao: str, app: str = "") -> bool:
    if not WINDOWS:
        return False
    s = _escolher_sessao(app)
    if s is None:
        return False
    metodo = {"play": s.try_play_async, "pausar": s.try_pause_async, "alternar": s.try_toggle_play_pause_async,
              "proxima": s.try_skip_next_async, "anterior": s.try_skip_previous_async,
              "parar": s.try_stop_async}[acao]

    async def chamar():
        return await metodo()
    try:
        return bool(_rodar_async(chamar))
    except Exception:
        return False


def _abrir_spotify_e_tocar() -> bool:
    """Abre o Spotify se estiver fechado e dá play quando ele aparecer."""
    try:
        os.startfile("spotify:")
    except OSError:
        return False
    for _ in range(20):
        time.sleep(0.5)
        if _escolher_sessao("spotify") is not None:
            time.sleep(1)
            return _midia_direta("play", "spotify")
    return False


@skill("controle_midia", "Controla a música/vídeo: play, pausar, proxima, anterior, parar. "
       "Use app='spotify' quando o usuário falar do Spotify.",
       {"acao": P("string", "play, pausar, proxima, anterior ou parar"),
        "app": P("string", "Player específico, ex.: spotify (opcional)")}, ["acao"])
def controle_midia(acao: str, app: str = ""):
    a = acao.lower()
    app = (app or "").lower()
    if "prox" in a or "próx" in a or "pula" in a:
        acao_n, fala, vk = "proxima", "Próxima.", VK["proxima"]
    elif "ant" in a or "volta" in a:
        acao_n, fala, vk = "anterior", "Voltando.", VK["anterior"]
    elif "paus" in a:
        acao_n, fala, vk = "pausar", "Pausado.", VK["play"]
    elif "para" in a:
        acao_n, fala, vk = "parar", "Parei.", VK["parar"]
    elif "altern" in a:
        acao_n, fala, vk = "alternar", "Feito.", VK["play"]
    else:
        acao_n, fala, vk = "play", "Dando play.", VK["play"]
    if _midia_direta(acao_n, app):
        return fala
    if "spotify" in app and acao_n == "play":
        return "Abri o Spotify e dei play." if _abrir_spotify_e_tocar() else "Abri o Spotify."
    _tecla(vk)  # sem acesso direto ao player: tecla de mídia do Windows
    return fala


@skill("musica_atual", "Diz qual música está tocando agora.")
def musica_atual():
    s = _escolher_sessao()
    if s is None:
        return "Não tem nada tocando agora."

    async def props():
        return await s.try_get_media_properties_async()
    try:
        p = _rodar_async(props)
    except Exception:
        return "Não consegui ver o que está tocando."
    if not p.title:
        return "Não consegui ver o que está tocando."
    estado = "Tocando" if s.get_playback_info().playback_status == 4 else "Pausado"
    return f"{estado}: {p.title}" + (f", de {p.artist}." if p.artist else ".")


@skill("volume", "Ajusta o volume do PC: aumentar, diminuir, mudo ou um nível de 0 a 100.",
       {"acao": P("string", "aumentar, diminuir, mudo"), "nivel": P("integer", "Nível 0-100 (opcional)")})
def volume(acao: str = "", nivel: int | None = None):
    if nivel is not None:
        _tecla(VK["volume_menos"], 50)
        _tecla(VK["volume_mais"], max(0, min(50, round(int(nivel) / 2))))
        return f"Volume em {nivel}%."
    a = (acao or "").lower()
    if "mud" in a or "silenc" in a:
        _tecla(VK["mudo"]); return "Mudo alternado."
    if "dimin" in a or "abaix" in a or "menos" in a:
        _tecla(VK["volume_menos"], 5); return "Abaixei o volume."
    _tecla(VK["volume_mais"], 5)
    return "Aumentei o volume."


def _youtube_primeiro(busca: str) -> str | None:
    try:
        html = requests.get("https://www.youtube.com/results", params={"search_query": busca},
                            headers={"User-Agent": "Mozilla/5.0", "Accept-Language": "pt-BR"}, timeout=8).text
        m = re.search(r'"videoId":"([\w-]{11})"', html)
        return m[1] if m else None
    except requests.RequestException:
        return None


@skill("tocar_musica", "Toca uma música, artista, playlist ou estilo (ex.: 'Henrique e Juliano', 'lofi para estudar').",
       {"busca": P("string", "O que tocar"), "onde": P("string", "youtube ou spotify (opcional)")}, ["busca"])
def tocar_musica(busca: str, onde: str = ""):
    player = (onde or config.get("player_musica", "youtube")).lower()
    if "spot" in player:
        try:
            os.startfile(f"spotify:search:{urllib.parse.quote(busca)}") if WINDOWS else webbrowser.open(
                f"https://open.spotify.com/search/{urllib.parse.quote(busca)}")
            return f"Abri {busca} no Spotify."
        except OSError:
            pass
    vid = _youtube_primeiro(busca)
    if vid:
        webbrowser.open(f"https://www.youtube.com/watch?v={vid}")
        return f"Tocando {busca}."
    webbrowser.open(f"https://www.youtube.com/results?search_query={urllib.parse.quote(busca)}")
    return f"Abri a busca por {busca}."


# ---------- Abrir programas e sites ----------
SITES = {"youtube": "https://youtube.com", "google": "https://google.com", "gmail": "https://mail.google.com",
         "whatsapp": "https://web.whatsapp.com", "instagram": "https://instagram.com", "netflix": "https://netflix.com",
         "github": "https://github.com", "chatgpt": "https://chat.openai.com", "claude": "https://claude.ai",
         "twitter": "https://x.com", "x": "https://x.com", "facebook": "https://facebook.com",
         "agenda": "https://calendar.google.com", "drive": "https://drive.google.com", "mapas": "https://maps.google.com",
         "tiktok": "https://tiktok.com", "twitch": "https://twitch.tv", "linkedin": "https://linkedin.com"}
APPS_WIN = {"calculadora": "calc", "bloco de notas": "notepad", "notepad": "notepad", "explorador": "explorer",
            "arquivos": "explorer", "paint": "mspaint", "configurações": "ms-settings:", "configuracoes": "ms-settings:",
            "gerenciador de tarefas": "taskmgr", "terminal": "wt", "prompt": "cmd", "spotify": "spotify:",
            "câmera": "microsoft.windows.camera:", "camera": "microsoft.windows.camera:", "loja": "ms-windows-store:",
            "relógio": "ms-clock:", "email": "outlookmail:", "word": "winword", "excel": "excel",
            "powerpoint": "powerpnt", "steam": "steam://open/main", "discord": "discord:", "vscode": "code",
            "vs code": "code"}


def _atalhos_menu_iniciar() -> list[Path]:
    pastas = [Path(os.environ.get("PROGRAMDATA", "C:/ProgramData")) / "Microsoft/Windows/Start Menu/Programs",
              Path(os.environ.get("APPDATA", "")) / "Microsoft/Windows/Start Menu/Programs",
              Path.home() / "Desktop", Path(os.environ.get("PUBLIC", "C:/Users/Public")) / "Desktop"]
    out = []
    for p in pastas:
        if p.exists():
            out += list(p.rglob("*.lnk")) + list(p.rglob("*.url"))
    return out


def _sem_acento(s: str) -> str:
    import unicodedata
    return "".join(c for c in unicodedata.normalize("NFD", s.lower()) if unicodedata.category(c) != "Mn")


@skill("abrir", "Abre um programa, site ou pasta do computador (ex.: Chrome, Spotify, YouTube, Downloads).",
       {"nome": P("string", "Nome do app, site ou pasta")}, ["nome"])
def abrir(nome: str):
    n = nome.lower().strip().removeprefix("o ").removeprefix("a ")
    if re.match(r"^(https?://|www\.)|\.(com|br|net|org|io|ai)(/|$)", n):
        webbrowser.open(n if n.startswith("http") else "https://" + n)
        return f"Abrindo {nome}."
    pastas = {"downloads": "Downloads", "documentos": "Documents", "imagens": "Pictures", "fotos": "Pictures",
              "músicas": "Music", "vídeos": "Videos", "área de trabalho": "Desktop", "desktop": "Desktop"}
    for k, v in pastas.items():
        if k in n:
            p = Path.home() / v
            os.startfile(p) if WINDOWS else subprocess.Popen(["xdg-open", str(p)])
            return f"Abrindo {k}."
    if WINDOWS:
        if n in APPS_WIN:
            try:
                os.startfile(APPS_WIN[n]) if ":" in APPS_WIN[n] else subprocess.Popen(APPS_WIN[n], shell=True)
                return f"Abrindo {nome}."
            except OSError:
                pass
        alvo = _sem_acento(n)
        melhores = sorted((a for a in _atalhos_menu_iniciar() if alvo in _sem_acento(a.stem)
                           and "uninstall" not in a.stem.lower() and "desinstalar" not in _sem_acento(a.stem)),
                          key=lambda a: len(a.stem))
        if melhores:
            os.startfile(melhores[0])
            return f"Abrindo {melhores[0].stem}."
    if n in SITES:
        webbrowser.open(SITES[n])
        return f"Abrindo {nome}."
    if shutil.which(n):
        subprocess.Popen([n])
        return f"Abrindo {nome}."
    webbrowser.open(f"https://www.google.com/search?q={urllib.parse.quote(nome)}")
    return f"Não achei {nome} instalado, então pesquisei para você."


@skill("fechar_programa", "Fecha um programa aberto.", {"nome": P("string", "Nome do programa")}, ["nome"],
       permission="fechar_programas", confirm=lambda nome: f"Posso fechar o {nome}? Coisas não salvas podem se perder.")
def fechar_programa(nome: str):
    alvo = _sem_acento(nome).replace(" ", "")
    mortos = set()
    for p in psutil.process_iter(["name", "pid"]):
        pn = _sem_acento(p.info["name"] or "").replace(".exe", "")
        if alvo in pn and p.pid != os.getpid():
            try:
                p.terminate()
                mortos.add(p.info["name"])
            except psutil.Error:
                pass
    return f"Fechei {', '.join(mortos)}." if mortos else f"Não achei {nome} aberto."


# ---------- Status do PC ----------
@skill("status_pc", "Diz como está o computador: processador, memória, disco, bateria e o que está pesando.")
def status_pc():
    cpu = psutil.cpu_percent(interval=0.6)
    mem = psutil.virtual_memory()
    disco = psutil.disk_usage(Path.home().anchor or "/")
    partes = [f"Processador em {cpu:.0f}%", f"memória em {mem.percent:.0f}%",
              f"disco com {disco.free / 1e9:.0f} GB livres"]
    bat = psutil.sensors_battery() if hasattr(psutil, "sensors_battery") else None
    if bat:
        partes.append(f"bateria em {bat.percent:.0f}%{' carregando' if bat.power_plugged else ''}")
    procs = []
    for p in psutil.process_iter(["name", "memory_info"]):
        try:
            procs.append((p.info["memory_info"].rss, p.info["name"]))
        except (psutil.Error, AttributeError, TypeError):
            pass
    agrupado: dict[str, int] = {}
    for rss, n in procs:
        agrupado[n] = agrupado.get(n, 0) + rss
    top = sorted(agrupado.items(), key=lambda x: -x[1])[:3]
    txt = ", ".join(partes) + "."
    if top:
        txt += " O que mais pesa: " + ", ".join(f"{n.replace('.exe', '')} ({v / 1e9:.1f} GB)" for n, v in top) + "."
    if mem.percent > 85 or cpu > 85:
        txt += " Está bem carregado; se quiser, eu limpo os arquivos temporários."
    events.emit("painel", pc={"cpu": cpu, "mem": mem.percent, "disco_livre": round(disco.free / 1e9)})
    return txt


@skill("limpar_pc", "Limpa arquivos temporários para liberar espaço e deixar o PC mais leve.",
       permission="organizar_arquivos", confirm=lambda: "Posso apagar os arquivos temporários do sistema?")
def limpar_pc():
    total = 0
    for pasta in {Path(tempfile.gettempdir())}:
        for f in pasta.iterdir():
            try:
                if f.is_file():
                    if time.time() - f.stat().st_mtime > 86400:  # só arquivos com mais de 1 dia
                        total += f.stat().st_size
                        f.unlink()
                elif f.is_dir() and time.time() - f.stat().st_mtime > 86400:
                    tam = sum(x.stat().st_size for x in f.rglob("*") if x.is_file())
                    shutil.rmtree(f)
                    total += tam
            except (OSError, PermissionError):
                pass
    return f"Pronto! Liberei {total / 1e6:.0f} MB de arquivos temporários."


# ---------- Desligar ----------
@skill("desligar_pc", "Desliga, reinicia ou suspende o PC, agora ou daqui a alguns minutos.",
       {"acao": P("string", "desligar, reiniciar ou suspender"), "minutos": P("integer", "Daqui a quantos minutos (0 = agora)")},
       permission="desligar_pc",
       confirm=lambda acao="desligar", minutos=0: f"Confirma {acao or 'desligar'} o PC"
       + (f" em {minutos} minutos" if minutos else " agora") + "?")
def desligar_pc(acao: str = "desligar", minutos: int = 0):
    seg = max(0, int(minutos or 0)) * 60
    a = (acao or "desligar").lower()
    if not WINDOWS:
        cmd = {"reiniciar": "reboot", "suspender": "suspend"}.get(a, "poweroff")
        subprocess.Popen(["bash", "-c", f"sleep {seg}; systemctl {cmd}"])
    elif "suspen" in a or "dorm" in a:
        threading.Timer(seg, lambda: subprocess.run("rundll32.exe powrprof.dll,SetSuspendState 0,1,0", shell=True)).start()
    else:
        flag = "/r" if "reinic" in a else "/s"
        subprocess.run(["shutdown", flag, "/t", str(seg)], check=False)
    quando = f"em {minutos} minutos" if seg else "agora"
    return f"Ok, vou {a} o PC {quando}. Diga 'cancela o desligamento' se mudar de ideia."


@skill("cancelar_desligamento", "Cancela um desligamento agendado.")
def cancelar_desligamento():
    if WINDOWS:
        subprocess.run(["shutdown", "/a"], check=False)
    return "Desligamento cancelado."


@skill("bloquear_pc", "Bloqueia a tela do computador.")
def bloquear_pc():
    if WINDOWS:
        import ctypes
        ctypes.windll.user32.LockWorkStation()
    return "Tela bloqueada."


# ---------- Área de transferência ----------
_historico_clip: list[str] = []


def monitor_clipboard():
    import pyperclip
    ultimo = ""
    while True:
        try:
            atual = pyperclip.paste()
            if atual and atual != ultimo and len(atual) < 5000:
                ultimo = atual
                if atual in _historico_clip:
                    _historico_clip.remove(atual)
                _historico_clip.insert(0, atual)
                del _historico_clip[50:]
                events.emit("painel", copiados=_historico_clip[:15])
        except Exception:
            pass
        time.sleep(1)


@skill("copiar_pix", "Copia a chave Pix do usuário para a área de transferência.")
def copiar_pix():
    chave = config["chave_pix"]
    if not chave:
        return "Você ainda não cadastrou sua chave Pix. Coloque nas configurações."
    import pyperclip
    pyperclip.copy(chave)
    return "Chave Pix copiada. É só colar."


@skill("copiar_texto", "Copia um texto para a área de transferência.", {"texto": P("string", "Texto")}, ["texto"])
def copiar_texto(texto: str):
    import pyperclip
    pyperclip.copy(texto)
    return "Copiado."


@skill("historico_copiados", "Lê os últimos textos copiados.")
def historico_copiados():
    if not _historico_clip:
        return "Ainda não copiei nada desde que liguei."
    return "Últimos copiados: " + "; ".join(t[:60] for t in _historico_clip[:5])


@skill("info_sistema", "Informações do computador (sistema, processador, placa de vídeo).")
def info_sistema():
    ram = psutil.virtual_memory().total / 1e9
    return f"{platform.system()} {platform.release()}, {psutil.cpu_count()} núcleos, {ram:.0f} GB de RAM."


def iniciar_monitores():
    threading.Thread(target=monitor_clipboard, daemon=True, name="clipboard").start()
