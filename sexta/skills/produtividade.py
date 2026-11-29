"""Timers, lembretes, alarmes, tarefas, notas, água e foco (Pomodoro)."""
from __future__ import annotations

import re
import threading
import time
import uuid
from datetime import date, datetime, timedelta

from .. import events
from ..config import Store
from .registry import P, skill

timers = Store("timers", [])
lembretes = Store("lembretes", [])
tarefas = Store("tarefas", [])
notas = Store("notas", [])
habitos = Store("habitos", {"agua_meta": 8, "agua": {}})

NUM_PALAVRAS = {"um": 1, "uma": 1, "dois": 2, "duas": 2, "três": 3, "tres": 3, "quatro": 4, "cinco": 5,
                "seis": 6, "sete": 7, "oito": 8, "nove": 9, "dez": 10, "onze": 11, "doze": 12, "quinze": 15,
                "vinte": 20, "trinta": 30, "quarenta": 40, "quarenta e cinco": 45, "cinquenta": 50,
                "meia": 0.5, "sessenta": 60, "noventa": 90}


def _num(s: str) -> float | None:
    s = s.strip().lower().replace(",", ".")
    try:
        return float(s)
    except ValueError:
        return NUM_PALAVRAS.get(s)


def parse_duracao(txt: str) -> float | None:
    """'10 minutos', '1 hora e meia', '30 segundos' -> segundos."""
    t = txt.lower()
    total = 0.0
    achou = False
    for m in re.finditer(r"(\d+(?:[.,]\d+)?|[a-zçê]+(?: e cinco)?)\s*(h\b|horas?|min\b|minutos?|s\b|seg\b|segundos?)", t):
        n = _num(m[1])
        if n is None:
            continue
        u = m[2]
        total += n * (3600 if u.startswith("h") else 60 if u.startswith("m") else 1)
        achou = True
    if re.search(r"hora[s]? e meia", t):
        total += 1800
    elif re.search(r"\bmeia hora\b", t):
        total = 1800 if not achou else total
        achou = True
    return total if achou and total > 0 else None


def parse_quando(txt: str) -> datetime | None:
    """'em 30 minutos', 'daqui a 2 horas', 'às 15h30', 'amanhã às 9', '15:00'."""
    t = txt.lower()
    agora = datetime.now()
    if re.search(r"\b(em|daqui a|daqui)\b", t) or re.search(r"\d\s*(min|minutos?|horas?|segundos?)", t):
        d = parse_duracao(t)
        if d and not re.search(r"\bàs\b|\bas\b\s*\d|\d{1,2}:\d{2}|\d{1,2}h\d", t):
            return agora + timedelta(seconds=d)
    m = re.search(r"(\d{1,2})\s*(?::|h)\s*(\d{2})?|(?:às|as|ao meio[- ]dia|meia[- ]noite)\s*(\d{1,2})?", t)
    if "meio-dia" in t or "meio dia" in t:
        h, mi = 12, 0
    elif "meia-noite" in t or "meia noite" in t:
        h, mi = 0, 0
    elif m and (m[1] or m[3]):
        h = int(m[1] or m[3])
        mi = int(m[2]) if m[2] else 0
        if ("da tarde" in t or "da noite" in t) and h < 12:
            h += 12
    else:
        return None
    alvo = agora.replace(hour=h % 24, minute=mi, second=0, microsecond=0)
    if "amanhã" in t or "amanha" in t:
        alvo += timedelta(days=1)
    elif alvo <= agora:
        alvo += timedelta(days=1)
    return alvo


def _fmt_dur(seg: float) -> str:
    seg = int(round(seg))
    h, r = divmod(seg, 3600)
    m, s = divmod(r, 60)
    partes = []
    if h:
        partes.append(f"{h} hora{'s' if h > 1 else ''}")
    if m:
        partes.append(f"{m} minuto{'s' if m > 1 else ''}")
    if s and not h:
        partes.append(f"{s} segundo{'s' if s > 1 else ''}")
    return " e ".join(partes) or "0 segundos"


def _sync_ui():
    events.emit("painel", timers=timers.data, lembretes=[l for l in lembretes.data if not l.get("feito")],
                tarefas=tarefas.data, agua=agua_hoje())


# ---------- Timers ----------
@skill("criar_timer", "Cria um timer (cronômetro regressivo) com nome opcional.",
       {"segundos": P("number", "Duração em segundos"), "nome": P("string", "Nome do timer, ex.: pizza")},
       ["segundos"])
def criar_timer(segundos: float, nome: str = ""):
    seg = float(segundos)
    if seg <= 0:
        return "Duração inválida."
    t = {"id": uuid.uuid4().hex[:6], "nome": nome or "timer", "fim": time.time() + seg, "total": seg}
    timers.data.append(t)
    timers.save()
    _sync_ui()
    return f"Timer de {_fmt_dur(seg)}{' para ' + nome if nome else ''} iniciado."


@skill("listar_timers", "Diz quanto falta nos timers ativos.")
def listar_timers():
    ativos = [t for t in timers.data if t["fim"] > time.time()]
    if not ativos:
        return "Nenhum timer ativo."
    return " ".join(f"{t['nome'].capitalize()}: faltam {_fmt_dur(t['fim'] - time.time())}." for t in ativos)


@skill("cancelar_timer", "Cancela um timer pelo nome, ou todos.", {"nome": P("string", "Nome do timer ou 'todos'")})
def cancelar_timer(nome: str = "todos"):
    antes = len(timers.data)
    if not nome or nome.lower() in ("todos", "tudo"):
        timers.data.clear()
    else:
        timers.data[:] = [t for t in timers.data if nome.lower() not in t["nome"].lower()]
    timers.save()
    _sync_ui()
    n = antes - len(timers.data)
    return f"Cancelei {n} timer{'s' if n != 1 else ''}." if n else "Não achei esse timer."


# ---------- Lembretes e alarmes ----------
@skill("criar_lembrete", "Cria um lembrete ou alarme para um horário. Use 'quando' como texto natural "
       "('em 30 minutos', 'às 15h', 'amanhã às 9').",
       {"texto": P("string", "Do que lembrar"), "quando": P("string", "Quando avisar"),
        "repetir": P("string", "nunca, diario, semanal"), "alarme": P("boolean", "Tocar som de alarme")},
       ["texto", "quando"])
def criar_lembrete(texto: str, quando: str, repetir: str = "nunca", alarme: bool = False):
    alvo = parse_quando(quando)
    if not alvo:
        return f"Não entendi o horário '{quando}'."
    l = {"id": uuid.uuid4().hex[:6], "texto": texto.strip() or "Lembrete", "quando": alvo.timestamp(),
         "repetir": repetir or "nunca", "alarme": bool(alarme), "feito": False, "avisado_antes": False, "criado": time.time()}
    lembretes.data.append(l)
    lembretes.save()
    _sync_ui()
    quando_txt = alvo.strftime("%H:%M")
    if alvo.date() != date.today():
        quando_txt = ("amanhã às " if alvo.date() == date.today() + timedelta(days=1) else alvo.strftime("%d/%m às ")) + quando_txt
    else:
        quando_txt = "às " + quando_txt
    tipo = "Alarme" if alarme else "Lembrete"
    return f"{tipo} marcado {quando_txt}: {l['texto']}."


@skill("listar_lembretes", "Lista os próximos lembretes e alarmes.")
def listar_lembretes():
    prox = sorted([l for l in lembretes.data if not l["feito"]], key=lambda l: l["quando"])[:6]
    if not prox:
        return "Você não tem lembretes."
    return "Seus lembretes: " + "; ".join(
        f"{datetime.fromtimestamp(l['quando']).strftime('%d/%m %H:%M')} {l['texto']}" for l in prox) + "."


@skill("cancelar_lembrete", "Cancela lembretes que contenham um texto, ou todos.",
       {"texto": P("string", "Parte do texto do lembrete, ou 'todos'")}, ["texto"])
def cancelar_lembrete(texto: str):
    antes = len(lembretes.data)
    if texto.lower() in ("todos", "tudo"):
        lembretes.data.clear()
    else:
        lembretes.data[:] = [l for l in lembretes.data if texto.lower() not in l["texto"].lower()]
    lembretes.save()
    _sync_ui()
    return f"Cancelei {antes - len(lembretes.data)} lembrete(s)."


# ---------- Tarefas ----------
@skill("adicionar_tarefa", "Adiciona uma tarefa na lista de afazeres.",
       {"texto": P("string", "A tarefa"), "prioridade": P("string", "alta, normal ou baixa"),
        "lista": P("string", "Nome da lista, ex.: compras, trabalho")}, ["texto"])
def adicionar_tarefa(texto: str, prioridade: str = "normal", lista: str = "geral"):
    tarefas.data.append({"id": uuid.uuid4().hex[:6], "texto": texto.strip(), "prioridade": prioridade or "normal",
                         "lista": (lista or "geral").lower(), "feita": False, "criada": time.time(), "sub": []})
    tarefas.save()
    _sync_ui()
    return f"Anotado na lista {lista or 'geral'}: {texto}."


@skill("listar_tarefas", "Lê as tarefas pendentes.", {"lista": P("string", "Nome da lista (opcional)")})
def listar_tarefas(lista: str = ""):
    pend = [t for t in tarefas.data if not t["feita"] and (not lista or t["lista"] == lista.lower())]
    if not pend:
        return "Nenhuma tarefa pendente. Tudo em dia!"
    ordem = {"alta": 0, "normal": 1, "baixa": 2}
    pend.sort(key=lambda t: ordem.get(t["prioridade"], 1))
    return f"Você tem {len(pend)} tarefa(s): " + "; ".join(t["texto"] for t in pend[:8]) + "."


@skill("concluir_tarefa", "Marca uma tarefa como feita.", {"texto": P("string", "Parte do texto da tarefa")}, ["texto"])
def concluir_tarefa(texto: str):
    for t in tarefas.data:
        if not t["feita"] and texto.lower() in t["texto"].lower():
            t["feita"] = True
            tarefas.save()
            _sync_ui()
            return f"Feito: {t['texto']}. Mandou bem!"
    return "Não achei essa tarefa."


@skill("limpar_tarefas_feitas", "Apaga as tarefas já concluídas.")
def limpar_tarefas_feitas():
    antes = len(tarefas.data)
    tarefas.data[:] = [t for t in tarefas.data if not t["feita"]]
    tarefas.save()
    _sync_ui()
    return f"Limpei {antes - len(tarefas.data)} tarefa(s) concluída(s)."


# ---------- Notas ----------
@skill("anotar", "Salva uma anotação rápida.", {"texto": P("string", "O que anotar")}, ["texto"])
def anotar(texto: str):
    notas.data.append({"texto": texto.strip(), "quando": time.time()})
    notas.save()
    events.emit("painel", notas=notas.data[-20:])
    return "Anotado."


@skill("ler_notas", "Lê as últimas anotações.")
def ler_notas():
    if not notas.data:
        return "Você não tem anotações."
    return "Suas últimas notas: " + "; ".join(n["texto"] for n in notas.data[-5:]) + "."


# ---------- Água ----------
def agua_hoje() -> dict:
    hoje = date.today().isoformat()
    return {"copos": habitos.data["agua"].get(hoje, 0), "meta": habitos.data.get("agua_meta", 8)}


@skill("beber_agua", "Registra copos de água bebidos hoje.", {"copos": P("integer", "Quantos copos (padrão 1)")})
def beber_agua(copos: int = 1):
    hoje = date.today().isoformat()
    habitos.data["agua"][hoje] = habitos.data["agua"].get(hoje, 0) + int(copos or 1)
    habitos.save()
    a = agua_hoje()
    _sync_ui()
    falta = a["meta"] - a["copos"]
    return f"{a['copos']} de {a['meta']} copos hoje." + (" Meta batida, parabéns!" if falta <= 0 else f" Faltam {falta}.")


# ---------- Foco / Pomodoro ----------
_foco = {"ativo": False}


@skill("modo_foco", "Inicia uma sessão de foco estilo Pomodoro (padrão 25 min de foco e 5 de pausa). "
       "Use também para 'modo estudo'.",
       {"minutos": P("integer", "Minutos de foco"), "ciclos": P("integer", "Quantos ciclos (padrão 4)")})
def modo_foco(minutos: int = 25, ciclos: int = 4):
    minutos, ciclos = int(minutos or 25), int(ciclos or 4)
    _foco.update(ativo=True)
    events.emit("modo", modo="foco", minutos=minutos)

    def rodar():
        for c in range(ciclos):
            if not _foco["ativo"]:
                return
            criar_timer(minutos * 60, f"foco {c + 1}")
            _esperar(minutos * 60)
            if not _foco["ativo"]:
                return
            pausa = 15 if c == ciclos - 1 else 5
            events.say(f"Ciclo {c + 1} concluído. Pausa de {pausa} minutos: levante, beba água.")
            criar_timer(pausa * 60, "pausa")
            _esperar(pausa * 60)
            if c < ciclos - 1 and _foco["ativo"]:
                events.say("Pausa acabou. De volta ao foco.")
        _foco["ativo"] = False
        events.emit("modo", modo="normal")
        events.say("Sessão de foco concluída. Excelente trabalho.")

    threading.Thread(target=rodar, daemon=True).start()
    return f"Modo foco ativado: {ciclos} ciclos de {minutos} minutos. Vou ficar quieta até a pausa."


def _esperar(seg: float):
    fim = time.time() + seg
    while time.time() < fim and _foco["ativo"]:
        time.sleep(1)


@skill("parar_foco", "Encerra o modo foco/estudo.")
def parar_foco():
    _foco["ativo"] = False
    cancelar_timer("foco")
    cancelar_timer("pausa")
    events.emit("modo", modo="normal")
    return "Modo foco encerrado."


# ---------- Agendador ----------
def _tocar_alarme(vezes: int = 3):
    try:
        import winsound
        for _ in range(vezes):
            for f in (880, 1175, 1568):
                winsound.Beep(f, 140)
            time.sleep(0.25)
    except Exception:
        print("\a")


def agendador():
    """Thread que dispara timers e lembretes."""
    ultimo_lembrete_agua = time.time()
    while True:
        agora = time.time()
        mudou = False
        for t in list(timers.data):
            if t["fim"] <= agora:
                timers.data.remove(t)
                mudou = True
                threading.Thread(target=_tocar_alarme, daemon=True).start()
                events.emit("notificacao", titulo="Timer", texto=f"{t['nome'].capitalize()} acabou!")
                if not t["nome"].startswith(("foco", "pausa")):
                    events.say(f"O timer {t['nome']} acabou!" if t["nome"] != "timer" else "Seu timer acabou!")
        if mudou:
            timers.save()
        mudou = False
        for l in lembretes.data:
            if l["feito"]:
                continue
            if not l["avisado_antes"] and 0 < l["quando"] - agora <= 300 and l["quando"] - l.get("criado", 0) > 900:
                l["avisado_antes"] = True
                mudou = True
            if l["quando"] <= agora:
                mudou = True
                if l["alarme"]:
                    threading.Thread(target=_tocar_alarme, args=(5,), daemon=True).start()
                events.emit("notificacao", titulo="Lembrete", texto=l["texto"])
                events.say(f"Lembrete: {l['texto']}")
                if l["repetir"] == "diario":
                    l["quando"] += 86400
                elif l["repetir"] == "semanal":
                    l["quando"] += 7 * 86400
                else:
                    l["feito"] = True
        if mudou:
            lembretes.data[:] = [l for l in lembretes.data if not l["feito"] or l["quando"] > agora - 86400]
            lembretes.save()
            _sync_ui()
        # lembrete de água a cada 2 horas, das 8h às 22h
        h = datetime.now().hour
        if agora - ultimo_lembrete_agua > 7200 and 8 <= h < 22 and not _foco["ativo"]:
            ultimo_lembrete_agua = agora
            a = agua_hoje()
            if a["copos"] < a["meta"]:
                events.emit("notificacao", titulo="Água", texto=f"Hora de beber água! {a['copos']}/{a['meta']} copos.")
        time.sleep(1)


def iniciar_agendador():
    threading.Thread(target=agendador, daemon=True, name="agendador").start()
