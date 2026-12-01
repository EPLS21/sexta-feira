"""Funções do dia a dia da Sexta-Feira.

Duas partes:
- `parse(folded, original, ctx)`: entende pedidos em português ("aumenta o som", "toca Linkin Park",
  "me lembra de ligar pro cliente às 15h"...) e devolve (ação, parâmetros) do catálogo.
- `Skills`: responde as ações da própria Sexta-Feira (horas, clima, cotações, sorteios, notas, timers e
  lembretes). Nada aqui executa comandos no PC: o que for no PC vira ação assinada do catálogo.
"""
from __future__ import annotations

import asyncio
import json
import logging
import random
import re
import secrets
import time
import urllib.parse
import urllib.request
from datetime import date, datetime, timedelta

from jarvis_protocol import fold

log = logging.getLogger("jarvis.skills")

# ------------------------------------------------------------------ sites e música
SITES = {
    "youtube": ("YouTube", "https://www.youtube.com/"),
    "youtube music": ("YouTube Music", "https://music.youtube.com/"),
    "netflix": ("Netflix", "https://www.netflix.com/"),
    "gmail": ("Gmail", "https://mail.google.com/"),
    "email": ("Gmail", "https://mail.google.com/"),
    "google": ("Google", "https://www.google.com/"),
    "instagram": ("Instagram", "https://www.instagram.com/"),
    "facebook": ("Facebook", "https://www.facebook.com/"),
    "twitter": ("X (Twitter)", "https://x.com/"),
    "tiktok": ("TikTok", "https://www.tiktok.com/"),
    "chatgpt": ("ChatGPT", "https://chatgpt.com/"),
    "claude": ("Claude", "https://claude.ai/"),
    "github": ("GitHub", "https://github.com/"),
    "whatsapp web": ("WhatsApp Web", "https://web.whatsapp.com/"),
    "twitch": ("Twitch", "https://www.twitch.tv/"),
    "prime video": ("Prime Video", "https://www.primevideo.com/"),
    "disney plus": ("Disney+", "https://www.disneyplus.com/"),
    "google drive": ("Google Drive", "https://drive.google.com/"),
    "drive": ("Google Drive", "https://drive.google.com/"),
    "google maps": ("Google Maps", "https://maps.google.com/"),
    "mapa": ("Google Maps", "https://maps.google.com/"),
    "agenda": ("Google Agenda", "https://calendar.google.com/"),
    "tradutor": ("Google Tradutor", "https://translate.google.com/"),
    "roblox": ("Roblox", "https://www.roblox.com/"),
}

MUSIC = {
    "youtube_music": ("YouTube Music", "https://music.youtube.com/search?q={q}"),
    "spotify": ("Spotify", "https://open.spotify.com/search/{q}"),
    "youtube": ("YouTube", "https://www.youtube.com/results?search_query={q}"),
    "deezer": ("Deezer", "https://www.deezer.com/search/{q}"),
    "browser": ("Google", "https://www.google.com/search?q={q}"),
}


def music_url(provider: str, query: str) -> tuple[str, str]:
    name, tpl = MUSIC.get(provider, MUSIC["youtube_music"])
    return name, tpl.format(q=urllib.parse.quote(query))


def first_youtube_video(query: str, timeout: float = 4.0) -> str | None:
    """Id do primeiro vídeo da busca do YouTube (para já tocar, em vez de só mostrar a busca)."""
    url = "https://www.youtube.com/results?search_query=" + urllib.parse.quote(query)
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0", "Accept-Language": "pt-BR"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            html = r.read(1_500_000).decode("utf-8", "ignore")
    except Exception:  # noqa: BLE001
        return None
    m = re.search(r'"videoId":"([A-Za-z0-9_-]{11})"', html)
    return m.group(1) if m else None


# ------------------------------------------------------------------ entender o pedido
_NUM_WORDS = {"um": 1, "uma": 1, "dois": 2, "duas": 2, "tres": 3, "quatro": 4, "cinco": 5, "seis": 6, "sete": 7,
              "oito": 8, "nove": 9, "dez": 10, "onze": 11, "doze": 12, "quinze": 15, "vinte": 20, "trinta": 30,
              "quarenta": 40, "cinquenta": 50, "sessenta": 60, "meia": 30}


def _num(text: str) -> int | None:
    text = text.strip()
    if text.isdigit():
        return int(text)
    total = 0
    for w in text.split():
        if w == "e":
            continue
        if w not in _NUM_WORDS:
            return None
        total += _NUM_WORDS[w]
    return total or None


_UNIT = r"(?P<unit>segundos?|seg|s|minutos?|min|m|horas?|h)"
_N = r"(?P<n>\d{1,4}|(?:um|uma|dois|duas|tres|quatro|cinco|seis|sete|oito|nove|dez|onze|doze|quinze|vinte|trinta|quarenta|cinquenta|sessenta|meia)(?: e (?:um|uma|dois|duas|tres|quatro|cinco|seis|sete|oito|nove))?)"


def _seconds(n: str, unit: str) -> int | None:
    v = _num(n)
    if v is None:
        return None
    u = unit[0]
    return v * (3600 if u == "h" else 60 if u == "m" else 1)


_COUNTDOWN = {"natal": (12, 25), "ano novo": (1, 1), "reveillon": (1, 1), "dia das criancas": (10, 12),
              "dia dos namorados": (6, 12), "halloween": (10, 31), "independencia": (9, 7)}
_CURRENCY = {"dolar": "USD", "dolares": "USD", "euro": "EUR", "euros": "EUR", "bitcoin": "BTC", "btc": "BTC",
             "libra": "GBP", "ethereum": "ETH"}


def parse(folded: str, original: str, ctx: dict) -> tuple[str, dict] | None:
    """Devolve (ação, parâmetros) ou None. `folded` = sem acentos/minúsculas, mesmo tamanho de `original`."""
    f = folded
    cut = lambda m, g: original[m.start(g):m.end(g)].strip(" .,!?")  # noqa: E731

    # --- volume
    if re.fullmatch(r"(?:(?:aumenta|aumente|sobe|suba|aumentar)\w* (?:o |a )?(?:som|volume|musica|audio)|mais alto)", f):
        return "volume", {"op": "up"}
    if re.fullmatch(r"(?:(?:abaixa|abaixe|diminui|diminua|baixa|baixe|abaixar)\w* (?:o |a )?(?:som|volume|musica|audio)|mais baixo)", f):
        return "volume", {"op": "down"}
    m = re.fullmatch(r"(?:(?:coloca|coloque|poe|ponha|deixa|deixe|bota) (?:o )?)?volume (?:em |no |para |pra |a )?(?P<v>\d{1,3}|maximo|minimo|metade)(?: ?%| por cento)?", f)
    if m:
        v = {"maximo": "100", "minimo": "0", "metade": "50"}.get(m.group("v"), m.group("v"))
        return "volume", {"op": "set", "level": str(min(100, int(v)))}
    if re.fullmatch(r"(?:muta|mute|silencia|silencie|tira o som|desmuta|volta o som)(?: o (?:pc|computador|som))?", f):
        return "volume", {"op": "mute"}

    # --- mídia
    if re.fullmatch(r"(?:pausa|pause|pausar|para a musica|pare a musica|continua a musica|continue a musica|despausa|play|da play|solta a musica)", f):
        return "media", {"op": "play_pause"}
    if re.fullmatch(r"(?:proxima|pula|pule|passa|passe)(?: (?:a )?(?:musica|faixa))?|proxima musica", f):
        return "media", {"op": "next"}
    if re.fullmatch(r"(?:anterior|musica anterior|volta (?:a )?musica|faixa anterior)", f):
        return "media", {"op": "previous"}

    # --- YouTube e pesquisa
    m = re.fullmatch(r"(?:abre|abra|coloca|coloque|poe|bota|mostra|toca|procura|pesquisa|busca)\w* (?:um |o )?(?:video|clipe)s? (?:de |do |da |sobre )?(?P<q>.+?)(?: no youtube)?", f) \
        or re.fullmatch(r"(?:pesquisa|pesquise|procura|procure|busca|busque) (?P<q>.+) no youtube", f)
    if m:
        q = cut(m, "q")
        vid = ctx.get("youtube_lookup", first_youtube_video)(q)
        url = f"https://www.youtube.com/watch?v={vid}" if vid else \
            "https://www.youtube.com/results?search_query=" + urllib.parse.quote(q)
        return "open_url", {"url": url, "title": f"o vídeo de {q} no YouTube"}
    m = re.fullmatch(r"(?:pesquisa|pesquise|pesquisar|procura no google|procure no google|busca no google|busque no google|joga no google|google) (?:por |sobre )?(?P<q>.+)", f)
    if m and not re.match(r"(?:arquivos?|documentos?)\b", m.group("q")):
        q = cut(m, "q")
        return "open_url", {"url": "https://www.google.com/search?q=" + urllib.parse.quote(q),
                            "title": f"a pesquisa por {q}"}

    # --- música ("toca ...")
    m = re.fullmatch(r"(?:toca|toque|tocar|coloca|coloque|bota|poe|ponha|quero ouvir|reproduz|reproduza)(?: (?:a |uma |as |o )?(?:musicas?|cancao|som|playlist)(?: de| do| da)?)? (?P<q>.+?)(?: no (?P<p>spotify|youtube music|youtube|deezer))?", f)
    if m and not re.fullmatch(r"(?:o |a )?(?:volume|som)\b.*", m.group("q")):
        q = cut(m, "q")
        provider = {"spotify": "spotify", "youtube music": "youtube_music", "youtube": "youtube",
                    "deezer": "deezer"}.get(m.group("p") or "", ctx.get("music_provider") or "youtube_music")
        name, url = music_url(provider, q)
        if provider in ("youtube", "youtube_music"):
            vid = ctx.get("youtube_lookup", first_youtube_video)(q)
            if vid:
                url = (f"https://music.youtube.com/watch?v={vid}" if provider == "youtube_music"
                       else f"https://www.youtube.com/watch?v={vid}")
        return "open_url", {"url": url, "title": f"{q} no {name}"}

    # --- sites conhecidos e atalhos ensinados
    m = re.fullmatch(r"(?:abre|abra|abrir|entra|entre|vai|va)(?: no| na| em| o| a)?(?: site (?:do |da |de )?)? ?(?P<s>.+)", f)
    if m:
        key = m.group("s").strip()
        for name, item in (ctx.get("shortcuts") or {}).items():
            if key == name:
                if item.get("kind") == "folder":
                    return "open_folder", {"path": item["target"], "name": item.get("label", name)}
                return "open_url", {"url": item["target"], "title": item.get("label", name)}
        if key in SITES:
            title, url = SITES[key]
            return "open_url", {"url": url, "title": title}

    # --- horas, datas e contagem
    if re.fullmatch(r"(?:que horas sao|que hora e|me diz as horas|horas|que horas e agora|sabe que horas sao)", f):
        return "tell_time", {"what": "time"}
    if re.fullmatch(r"(?:que dia e hoje|qual a data de hoje|que data e hoje|data de hoje|hoje e que dia)", f):
        return "tell_time", {"what": "date"}
    if re.fullmatch(r"(?:que dia da semana e hoje|hoje e que dia da semana)", f):
        return "tell_time", {"what": "weekday"}
    m = re.fullmatch(r"quantos dias faltam (?:pro|pra|para o|para a|para|ate o|ate a|ate) (?P<e>.+)", f)
    if m:
        return "countdown", {"event": m.group("e").strip()}

    # --- sorteios e diversão
    if re.fullmatch(r"(?:joga |tira )?cara ou coroa", f):
        return "chance", {"kind": "coin"}
    m = re.fullmatch(r"(?:joga|jogue|rola|role|lanca|lance) (?:um )?dado(?: de (?P<n>\d{1,3}) lados)?", f)
    if m:
        return "chance", {"kind": "dice", "hi": m.group("n") or "6"}
    m = re.fullmatch(r"(?:sorteia|sorteie|escolhe|escolha) um numero(?: (?:de|entre) (?P<a>\d{1,9}) (?:a|e|ate) (?P<b>\d{1,9}))?", f)
    if m:
        return "chance", {"kind": "number", "lo": m.group("a") or "1", "hi": m.group("b") or "100"}
    m = re.fullmatch(r"(?:pedra papel (?:e )?tesoura|jokenpo)?(?: (?P<p>pedra|papel|tesoura))?|(?P<q>pedra|papel|tesoura)", f)
    if m and f and (m.group("p") or m.group("q") or "tesoura" in f):
        return "chance", {"kind": "rps", "pick": (m.group("p") or m.group("q") or "")}
    if re.fullmatch(r"(?:me )?(?:conta|conte|fala|diz) (?:uma )?piada|piada", f):
        return "fun", {"kind": "joke"}
    if re.fullmatch(r"(?:me )?(?:conta|conte|fala|diz) (?:uma )?curiosidade|curiosidade", f):
        return "fun", {"kind": "fact"}

    # --- clima
    m = re.fullmatch(r"(?:vai chover|chove)(?: (?P<w>hoje|amanha))?(?: (?:em|no|na) (?P<c>.+))?", f)
    if m:
        return "weather", {"city": cut(m, "c") if m.group("c") else "aqui",
                           "when": "tomorrow" if m.group("w") == "amanha" else "today", "rain": "yes"}
    m = re.fullmatch(r"(?:como (?:esta|ta|vai estar|fica) )?(?:o )?(?:clima|tempo|previsao(?: do tempo)?|temperatura)(?: (?P<w>hoje|amanha|agora))?(?: (?:em|no|na|de|do|da|pra|para) (?P<c>.+?))?(?: (?P<w2>hoje|amanha|agora))?", f)
    if m and re.search(r"\b(?:clima|tempo|previsao|temperatura)\b", f):
        w = m.group("w") or m.group("w2") or "today"
        return "weather", {"city": cut(m, "c") if m.group("c") else "aqui",
                           "when": {"amanha": "tomorrow", "agora": "now", "hoje": "today"}.get(w, w)}
    if re.fullmatch(r"(?:ta|esta|vai fazer) (?:frio|calor)(?: hoje| amanha)?", f):
        return "weather", {"city": "aqui", "when": "amanha" in f and "tomorrow" or "today"}

    # --- cotações
    m = re.fullmatch(r"(?:quanto (?:esta|ta|custa|vale)|qual (?:e )?(?:a )?(?:cotacao|valor)(?: do| da)?|cotacao(?: do| da)?|valor do|preco do) (?:o |a )?(?P<c>dolar(?:es)?|euros?|bitcoin|btc|libra|ethereum)(?: hoje)?", f)
    if m:
        return "quote", {"currency": _CURRENCY[m.group("c")]}

    # --- notas
    m = re.fullmatch(r"(?:anota|anote|anotar|salva|salve|guarda|guarde)(?: (?:ai|que|isso|uma nota))?(?: que)?:? (?P<t>.+)", f)
    if m:
        return "note_add", {"text": cut(m, "t")}
    if re.fullmatch(r"(?:mostra|mostre|le|leia|quais sao|ver|lista|liste)(?: as| os)? (?:minhas |meus )?(?:notas|anotacoes|lembretes|timers)|o que (?:eu )?anotei", f):
        return "notes_list", {}

    # --- timers e lembretes
    m = re.fullmatch(rf"(?:(?:coloca|coloque|poe|cria|crie|liga|ligue|faz|faca|marca|marque|programa) (?:um )?)?(?:timer|temporizador|cronometro|alarme) (?:de |para |pra )?{_N} ?{_UNIT}(?: (?:para|pra|pro) (?P<l>.+))?", f)
    if m:
        sec = _seconds(m.group("n"), m.group("unit"))
        if sec:
            minutes = max(1, round(sec / 60)) if sec >= 60 else 0
            return "timer", {"minutes": str(minutes) if minutes else f"0.{sec}",
                             "label": cut(m, "l") if m.group("l") else "Timer"}
    m = re.fullmatch(rf"(?:modo foco|foco|pomodoro)(?: (?:de )?{_N} ?(?:minutos?|min)?)?", f)
    if m:
        n = _num(m.group("n")) if m.group("n") else 25
        return "timer", {"minutes": str(n or 25), "label": "Foco"}
    m = re.fullmatch(rf"(?:me )?(?:lembra|lembre|avisa|avise)(?:-me| me)? (?:de |que |para |pra )?(?P<t>.+?) (?:em|daqui a|daqui) {_N} ?{_UNIT}", f) \
        or re.fullmatch(rf"(?:me )?(?:lembra|lembre|avisa|avise)(?:-me| me)? (?:em|daqui a|daqui) {_N} ?{_UNIT} (?:de |que |para |pra )?(?P<t>.+)", f)
    if m:
        sec = _seconds(m.group("n"), m.group("unit"))
        if sec:
            return "remind", {"text": cut(m, "t"), "seconds": str(sec)}
    m = re.fullmatch(r"(?:me )?(?:lembra|lembre|avisa|avise)(?:-me| me)? (?:de |que |para |pra )?(?P<t>.+?) (?:as|a|ao meio dia|para as|pras) ?(?P<h>\d{1,2})(?:(?:h|:| horas?(?: e)?)(?P<mm>\d{2})?)?(?: (?:horas?|h))?", f)
    if m:
        h, mm = int(m.group("h")), int(m.group("mm") or 0)
        if 0 <= h <= 23 and 0 <= mm <= 59:
            return "remind", {"text": cut(m, "t"), "at": f"{h:02d}:{mm:02d}"}
    if re.fullmatch(r"(?:cancela|cancele|para|pare|desliga|desligue)(?: o| os| todos os)? (?:timers?|alarmes?|lembretes?|cronometros?)", f):
        return "timers_cancel", {}

    # --- PC
    if re.fullmatch(r"(?:como (?:esta|ta) (?:o |meu )?(?:pc|computador|notebook)|(?:o |meu )?(?:pc|computador|notebook) (?:esta|ta) (?:lento|travando|pesado)|uso do (?:pc|computador)|status do (?:pc|computador)|o que (?:esta|ta) (?:travando|pesando)(?: o pc)?)", f):
        return "pc_status", {}
    m = re.fullmatch(r"(?:gera|gere|cria|crie|faz|faca) (?:uma )?senha(?: (?:forte|segura))?(?: de (?P<n>\d{1,2})(?: caracteres| digitos| letras)?)?", f)
    if m:
        return "gen_password", {"length": m.group("n") or "16"}
    m = re.fullmatch(r"(?:copia|copie|copiar)(?: o| a| meu| minha)? (?P<s>.+)", f)
    if m:
        name = m.group("s").strip()
        snippets = ctx.get("snippets") or {}
        for key, text in snippets.items():
            k = key.strip()
            if name in (k, "meu " + k, "minha " + k) or k.endswith(name) or name.endswith(k):
                return "copy_text", {"text": text, "name": key}
    if re.fullmatch(r"(?:suspende|suspenda|suspender|hiberna|hiberne|dorme|durma|coloca para dormir|poe para dormir)(?: o)?(?: (?:pc|computador|notebook))?", f):
        return "sleep_pc", {}
    return None


# ------------------------------------------------------------------ respostas da Sexta-Feira
WEEKDAYS = ["segunda-feira", "terça-feira", "quarta-feira", "quinta-feira", "sexta-feira", "sábado", "domingo"]
MONTHS = ["janeiro", "fevereiro", "março", "abril", "maio", "junho", "julho", "agosto", "setembro", "outubro",
          "novembro", "dezembro"]

JOKES = [
    "Por que o computador foi ao médico? Porque estava com um vírus… e ainda pegou uns bugs no caminho.",
    "O que o zero disse para o oito? Que cinto bonito!",
    "Por que o livro de matemática estava triste? Porque tinha muitos problemas.",
    "Qual é o café mais perigoso do mundo? O ex-presso.",
    "Por que a planta não fala? Porque ela é muda.",
    "O que é um vegetariano que come carne? Um ex-vegetariano.",
    "Por que o programador usa óculos? Porque ele não consegue C#.",
    "Como o elétron atende o telefone? Próton!",
    "O que o tomate foi fazer no banco? Tirar extrato.",
    "Qual o contrário de volátil? Vem cá, sobrinho.",
    "Por que o Wi-Fi terminou o namoro? Faltou conexão.",
    "O que acontece quando chove na Inglaterra? Vira Inglaterra molhada.",
]
FACTS = [
    "O primeiro bug de computador era um inseto de verdade: uma mariposa presa num relé, em 1947.",
    "O mel não estraga: já acharam mel comestível em tumbas egípcias com milhares de anos.",
    "Os polvos têm três corações e sangue azul.",
    "A Torre Eiffel cresce uns 15 centímetros no verão por causa do calor.",
    "Um dia em Vênus dura mais do que um ano em Vênus.",
    "As bananas são levemente radioativas, por causa do potássio.",
    "O cérebro humano funciona com mais ou menos a mesma energia de uma lâmpada de 20 watts.",
    "O coração de uma baleia-azul é do tamanho de um carro pequeno.",
    "A primeira mensagem enviada pela internet, em 1969, foi “LO”: o sistema caiu antes de completar “LOGIN”.",
    "As formigas não dormem como nós: tiram centenas de cochilos de um minuto por dia.",
    "O Brasil tem a maior biodiversidade do planeta.",
]

WMO = {0: "céu limpo", 1: "quase sem nuvens", 2: "poucas nuvens", 3: "nublado", 45: "neblina", 48: "neblina",
       51: "garoa fraca", 53: "garoa", 55: "garoa forte", 61: "chuva fraca", 63: "chuva", 65: "chuva forte",
       66: "chuva congelada", 67: "chuva congelada", 71: "neve fraca", 73: "neve", 75: "neve forte",
       80: "pancadas de chuva", 81: "pancadas de chuva", 82: "temporal", 95: "trovoadas",
       96: "trovoadas com granizo", 99: "trovoadas com granizo"}


def _get_json(url: str, timeout: float = 6.0) -> dict:
    req = urllib.request.Request(url, headers={"User-Agent": "SextaFeira/2.3"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read(2_000_000).decode("utf-8"))


class SkillError(Exception):
    pass


class Skills:
    """Respostas que a própria Sexta-Feira dá, e o relógio de timers e lembretes."""

    def __init__(self, center, fetch=_get_json, clock=time.time, rng=None):
        self.center, self.fetch, self.clock = center, fetch, clock
        self.rng = rng or random.SystemRandom()
        self._wcache: dict[str, tuple[float, dict]] = {}

    # ---------------------------------------------------------------- dados guardados
    def _list(self, key: str) -> list:
        return json.loads(self.center._kv_get(key) or "[]")

    def _save(self, key: str, items: list) -> None:
        self.center._kv_set(key, json.dumps(items, ensure_ascii=False))

    def now_local(self) -> datetime:
        return datetime.fromtimestamp(self.clock())

    # ---------------------------------------------------------------- executar
    async def run(self, action: str, params: dict, origin: str) -> str:
        fn = getattr(self, "_" + action)
        if asyncio.iscoroutinefunction(fn):
            return await fn(origin=origin, **params)
        return fn(origin=origin, **params)

    def _tell_time(self, what: str, origin: str) -> str:
        d = self.now_local()
        if what == "time":
            return f"São {d.hour}h{d.minute:02d}." if d.minute else f"São {d.hour} horas em ponto."
        if what == "weekday":
            return f"Hoje é {WEEKDAYS[d.weekday()]}."
        return f"Hoje é {WEEKDAYS[d.weekday()]}, {d.day} de {MONTHS[d.month - 1]} de {d.year}."

    def _countdown(self, event: str, origin: str) -> str:
        today = self.now_local().date()
        key = re.sub(r"^(?:o|a|os|as|meu|minha) ", "", fold(event.strip().lower()))
        months = [fold(x) for x in MONTHS]
        target = None
        if key in _COUNTDOWN:
            mth, day = _COUNTDOWN[key]
            target = date(today.year, mth, day)
        else:
            m = re.fullmatch(r"(?:dia )?(\d{1,2})(?:/| de )(\d{1,2}|" + "|".join(months) + ")", key)
            if m:
                mon = int(m.group(2)) if m.group(2).isdigit() else months.index(m.group(2)) + 1
                try:
                    target = date(today.year, mon, int(m.group(1)))
                except ValueError:
                    target = None
        if target is None:
            raise SkillError("Ainda não sei essa data. Diga, por exemplo: «quantos dias faltam pro Natal» ou «pro dia 15/08».")
        if target < today:
            target = target.replace(year=today.year + 1)
        n = (target - today).days
        if n == 0:
            return f"É hoje! {event[:1].upper() + event[1:]} é hoje."
        return f"Falta{'m' if n > 1 else ''} {n} dia{'s' if n > 1 else ''} para {event}."

    def _chance(self, kind: str, origin: str, lo: str = "1", hi: str = "6", pick: str = "") -> str:
        r = self.rng
        if kind == "coin":
            return f"Deu {r.choice(['cara', 'coroa'])}!"
        if kind == "dice":
            sides = max(2, min(1000, int(hi or 6)))
            return f"O dado de {sides} lados deu {r.randint(1, sides)}."
        if kind == "number":
            a, b = sorted((int(lo or 1), int(hi or 100)))
            return f"Sorteei o número {r.randint(a, b)} (de {a} a {b})."
        mine = r.choice(["pedra", "papel", "tesoura"])
        if not pick:
            return f"Eu escolho {mine}!"
        wins = {"pedra": "tesoura", "papel": "pedra", "tesoura": "papel"}
        if pick == mine:
            res = "Empate!"
        elif wins[pick] == mine:
            res = "Você ganhou!"
        else:
            res = "Eu ganhei!"
        return f"Eu escolhi {mine}. {res}"

    def _fun(self, kind: str, origin: str) -> str:
        return self.rng.choice(JOKES if kind == "joke" else FACTS)

    async def weather_data(self, city: str = "aqui") -> dict:
        """Clima atual e de amanhã (Open-Meteo, sem chave). Guardado por 15 minutos."""
        if city == "aqui":
            city = self.center.prefs().get("city") or "São Paulo"
        key = fold(city.lower())
        hit = self._wcache.get(key)
        if hit and self.clock() - hit[0] < 900:
            return hit[1]
        try:
            geo = await asyncio.to_thread(self.fetch, "https://geocoding-api.open-meteo.com/v1/search?count=1&language=pt&name="
                                          + urllib.parse.quote(city))
            place = (geo.get("results") or [None])[0]
            if not place:
                raise SkillError(f"Não achei a cidade «{city}».")
            q = (f"https://api.open-meteo.com/v1/forecast?latitude={place['latitude']}&longitude={place['longitude']}"
                 "&current=temperature_2m,apparent_temperature,weather_code&daily=temperature_2m_max,temperature_2m_min,"
                 "precipitation_probability_max,weather_code&timezone=auto&forecast_days=2")
            data = await asyncio.to_thread(self.fetch, q)
        except SkillError:
            raise
        except Exception as exc:  # noqa: BLE001
            raise SkillError("Não consegui ver o clima agora (sem internet no PC?).") from exc
        cur, daily = data.get("current") or {}, data.get("daily") or {}
        days = []
        for i in range(2):
            days.append({"max": round(daily["temperature_2m_max"][i]), "min": round(daily["temperature_2m_min"][i]),
                         "rain": (daily.get("precipitation_probability_max") or [0, 0])[i] or 0,
                         "code": (daily.get("weather_code") or [0, 0])[i],
                         "sky": WMO.get((daily.get("weather_code") or [0, 0])[i], "tempo variado")})
        out = {"city": place.get("name", city), "temp": round(cur.get("temperature_2m", days[0]["max"])),
               "code": cur.get("weather_code", days[0]["code"]),
               "sky": WMO.get(cur.get("weather_code"), days[0]["sky"]), "days": days}
        self._wcache[key] = (self.clock(), out)
        return out

    async def _weather(self, origin: str, city: str = "aqui", when: str = "today", rain: str = "no") -> str:
        w = await self.weather_data(city)
        i = 1 if when == "tomorrow" else 0
        d = w["days"][i]
        dia = "Amanhã" if i else "Hoje"
        name = w["city"]
        if rain == "yes":
            verdict = ("Sim, leve o guarda-chuva" if d["rain"] >= 60 else "Pode ser que chova" if d["rain"] >= 30
                       else "Não deve chover")
            return f"{verdict}: {dia.lower()} em {name} a chance de chuva é de {d['rain']}%."
        if i == 0:
            return (f"Agora em {name}: {w['temp']}°, {w['sky']}. {dia}: máxima de {d['max']}° e mínima de {d['min']}°, "
                    f"chance de chuva de {d['rain']}%.")
        return f"{dia} em {name}: {d['sky']}, máxima de {d['max']}° e mínima de {d['min']}°, chance de chuva de {d['rain']}%."

    async def _quote(self, currency: str, origin: str) -> str:
        try:
            data = await asyncio.to_thread(self.fetch, f"https://economia.awesomeapi.com.br/json/last/{currency}-BRL")
            bid = float(data[f"{currency}BRL"]["bid"])
            pct = float(data[f"{currency}BRL"].get("pctChange", 0))
        except Exception as exc:  # noqa: BLE001
            raise SkillError("Não consegui ver a cotação agora (sem internet no PC?).") from exc
        names = {"USD": "O dólar", "EUR": "O euro", "BTC": "O bitcoin", "GBP": "A libra", "ETH": "O ethereum"}
        valor = f"{bid:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
        sobe = f", {'subindo' if pct > 0 else 'caindo'} {abs(pct):.2f}% hoje".replace(".", ",") if pct else ""
        return f"{names[currency]} está em R$ {valor}{sobe}."

    # ---------------------------------------------------------------- notas, timers, lembretes
    def _note_add(self, text: str, origin: str) -> str:
        notes = self._list("notes")
        notes.insert(0, {"id": secrets.token_hex(4), "text": text, "at": self.clock()})
        self._save("notes", notes[:200])
        return f"Anotado: {text}"

    def _notes_list(self, origin: str) -> str:
        notes = self._list("notes")[:5]
        pend = self.pending()
        parts = []
        if pend:
            parts.append("Lembretes: " + "; ".join(f"{r['text']} às {self._hhmm(r['due'])}" for r in pend[:5]) + ".")
        if notes:
            parts.append("Notas: " + "; ".join(n["text"] for n in notes) + ".")
        return " ".join(parts) or "Você não tem notas nem lembretes. Diga «anota que…» ou «me lembra de…»."

    def _hhmm(self, ts: float) -> str:
        d = datetime.fromtimestamp(ts)
        return f"{d.hour}h{d.minute:02d}"

    def _add(self, kind: str, text: str, due: float, origin: str) -> dict:
        items = self._list("reminders")
        item = {"id": secrets.token_hex(4), "kind": kind, "text": text, "due": due, "origin": origin,
                "created": self.clock()}
        items.append(item)
        self._save("reminders", sorted(items, key=lambda x: x["due"])[:100])
        return item

    def _remind(self, text: str, origin: str, seconds: str = "", at: str = "") -> str:
        now = self.clock()
        if seconds:
            due = now + int(seconds)
        elif at:
            h, m = (int(x) for x in at.split(":"))
            d = self.now_local().replace(hour=h, minute=m, second=0, microsecond=0)
            if d.timestamp() <= now:
                d += timedelta(days=1)
            due = d.timestamp()
        else:
            raise SkillError("Diga quando: «em 30 minutos» ou «às 15h».")
        self._add("lembrete", text, due, origin)
        quando = self._hhmm(due)
        dia = "amanhã " if datetime.fromtimestamp(due).date() > self.now_local().date() else ""
        return f"Combinado: vou te lembrar de {text} {dia}às {quando}."

    def _timer(self, minutes: str, origin: str, label: str = "Timer") -> str:
        if minutes.startswith("0."):
            sec = int(minutes[2:])
        else:
            sec = int(float(minutes) * 60)
        if not 1 <= sec <= 24 * 3600:
            raise SkillError("O timer pode ir de 1 segundo a 24 horas.")
        self._add("timer", label, self.clock() + sec, origin)
        dur = f"{sec // 60} minuto{'s' if sec >= 120 else ''}" if sec >= 60 else f"{sec} segundos"
        return f"{'Modo foco' if label == 'Foco' else 'Timer'} de {dur} começou." + (
            f" Para: {label}." if label not in ("Timer", "Foco") else "")

    def _timers_cancel(self, origin: str) -> str:
        n = len(self.pending())
        self._save("reminders", [])
        return f"Cancelei {n} timer(s)/lembrete(s)." if n else "Não havia timers nem lembretes."

    def pending(self) -> list[dict]:
        return [r for r in self._list("reminders") if r["due"] > self.clock() - 5]

    def due(self) -> list[dict]:
        """Tira da lista e devolve os que já venceram."""
        items = self._list("reminders")
        now = self.clock()
        fired = [r for r in items if r["due"] <= now]
        if fired:
            self._save("reminders", [r for r in items if r["due"] > now])
        return fired

    def wellness_due(self) -> list[str]:
        """Lembretes de bem-estar (água, pausa), conforme os Ajustes."""
        p = self.center.prefs()
        out = []
        for key, text in (("water_every", "Hora de beber água! 💧"),
                          ("stretch_every", "Pausa: alongue o corpo e descanse os olhos por um minuto.")):
            every = int(p.get(key) or 0)
            if every <= 0:
                continue
            last_key = "last_" + key
            last = float(self.center._kv_get(last_key) or 0)
            now = self.clock()
            if not last:
                self.center._kv_set(last_key, str(now))
            elif now - last >= every * 60:
                self.center._kv_set(last_key, str(now))
                out.append(text)
        return out
