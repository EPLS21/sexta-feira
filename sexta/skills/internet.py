"""Habilidades que usam a internet (APIs gratuitas, sem cadastro)."""
from __future__ import annotations

import html
import re
import urllib.parse
import webbrowser
import xml.etree.ElementTree as ET
from datetime import date

import requests

from ..config import config
from .registry import P, skill

UA = {"User-Agent": "SextaFeira/1.0 (assistente pessoal)"}
_session = requests.Session()
_session.headers.update(UA)

WMO = {0: "céu limpo", 1: "quase limpo", 2: "parcialmente nublado", 3: "nublado", 45: "neblina", 48: "neblina",
       51: "garoa fraca", 53: "garoa", 55: "garoa forte", 61: "chuva fraca", 63: "chuva", 65: "chuva forte",
       66: "chuva congelante", 67: "chuva congelante", 71: "neve fraca", 73: "neve", 75: "neve forte",
       80: "pancadas de chuva", 81: "pancadas de chuva", 82: "temporal", 95: "trovoadas",
       96: "trovoadas com granizo", 99: "trovoadas com granizo"}


def _localizar(cidade: str | None):
    cidade = (cidade or config["cidade"] or "").strip()
    if cidade:
        r = _session.get("https://geocoding-api.open-meteo.com/v1/search",
                         params={"name": cidade, "count": 1, "language": "pt"}, timeout=8).json()
        if r.get("results"):
            x = r["results"][0]
            return x["latitude"], x["longitude"], x["name"]
    # sem cidade configurada: localização aproximada pelo IP
    r = _session.get("https://ipapi.co/json/", timeout=8).json()
    return r["latitude"], r["longitude"], r.get("city", "sua região")


@skill("previsao_tempo", "Mostra o clima atual e a previsão (chuva, temperatura) de uma cidade.",
       {"cidade": P("string", "Cidade (opcional; usa a configurada)"),
        "dia": P("string", "hoje ou amanha")})
def previsao_tempo(cidade: str = "", dia: str = "hoje"):
    lat, lon, nome = _localizar(cidade)
    r = _session.get("https://api.open-meteo.com/v1/forecast", params={
        "latitude": lat, "longitude": lon, "timezone": "auto", "forecast_days": 2,
        "current": "temperature_2m,apparent_temperature,weather_code,relative_humidity_2m",
        "daily": "temperature_2m_max,temperature_2m_min,precipitation_probability_max,weather_code",
    }, timeout=8).json()
    d = r["daily"]
    i = 1 if dia and dia.lower().startswith("aman") else 0
    chuva = d["precipitation_probability_max"][i] or 0
    resumo = WMO.get(d["weather_code"][i], "tempo variável")
    if i == 0:
        c = r["current"]
        txt = (f"Em {nome} agora faz {round(c['temperature_2m'])} graus, {WMO.get(c['weather_code'], '')}. "
               f"Hoje a máxima é {round(d['temperature_2m_max'][0])} e a mínima {round(d['temperature_2m_min'][0])}, ")
    else:
        txt = (f"Amanhã em {nome}: {resumo}, máxima de {round(d['temperature_2m_max'][1])} "
               f"e mínima de {round(d['temperature_2m_min'][1])} graus, ")
    txt += f"com {chuva}% de chance de chuva."
    if chuva >= 60:
        txt += " Melhor levar o guarda-chuva."
    return txt


MOEDAS = {"dolar": "USD", "dólar": "USD", "euro": "EUR", "libra": "GBP", "bitcoin": "BTC", "iene": "JPY",
          "peso": "ARS", "ethereum": "ETH", "franco": "CHF", "dólar canadense": "CAD", "yuan": "CNY"}


@skill("cotacao_moeda", "Mostra a cotação de uma moeda em reais (dólar, euro, libra, bitcoin...). Pode converter um valor.",
       {"moeda": P("string", "Nome ou código da moeda"), "valor": P("number", "Valor a converter (opcional)")},
       ["moeda"])
def cotacao_moeda(moeda: str, valor: float | None = None):
    m = moeda.lower().strip()
    code = MOEDAS.get(m) or (m.upper() if len(m) == 3 else None)
    if not code:
        for k, v in MOEDAS.items():
            if k in m:
                code = v
                break
    if not code:
        return f"Não conheço a moeda {moeda}."
    r = _session.get(f"https://economia.awesomeapi.com.br/json/last/{code}-BRL", timeout=8).json()
    q = r.get(f"{code}BRL")
    if not q:
        return f"Não achei a cotação de {moeda} agora."
    preco = float(q["bid"])
    var = float(q.get("pctChange", 0))
    seta = "subiu" if var > 0 else "caiu" if var < 0 else "ficou estável"
    preco_txt = f"{preco:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
    pct = f"{abs(var):.2f}".replace(".", ",")
    txt = f"O {q['name'].split('/')[0]} está R$ {preco_txt}, {seta} {pct}% hoje."
    if valor:
        total = f"{preco * float(valor):,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
        txt += f" {valor} dá R$ {total}."
    return txt


@skill("noticias", "Lê as principais notícias do dia (pode filtrar por assunto).",
       {"assunto": P("string", "Assunto opcional, ex.: tecnologia, futebol, economia")})
def noticias(assunto: str = ""):
    if assunto:
        url = "https://news.google.com/rss/search?q=" + urllib.parse.quote(assunto) + "&hl=pt-BR&gl=BR&ceid=BR:pt-419"
    else:
        url = "https://news.google.com/rss?hl=pt-BR&gl=BR&ceid=BR:pt-419"
    xml = _session.get(url, timeout=10).content
    itens = ET.fromstring(xml).findall(".//item")[:5]
    if not itens:
        return "Não consegui buscar as notícias agora."
    titulos = []
    for it in itens:
        t = html.unescape(it.findtext("title", ""))
        t = re.sub(r"\s+-\s+[^-]+$", "", t)  # remove " - Fonte"
        titulos.append(t)
    return "Principais notícias: " + ". ".join(f"{i+1}: {t}" for i, t in enumerate(titulos)) + "."


@skill("pesquisar_web", "Abre uma pesquisa no navegador (Google ou YouTube).",
       {"termo": P("string", "O que pesquisar"), "onde": P("string", "google ou youtube")}, ["termo"])
def pesquisar_web(termo: str, onde: str = "google"):
    q = urllib.parse.quote(termo)
    if onde and "you" in onde.lower():
        webbrowser.open(f"https://www.youtube.com/results?search_query={q}")
        return f"Pesquisando {termo} no YouTube."
    webbrowser.open(f"https://www.google.com/search?q={q}")
    return f"Pesquisando {termo}."


@skill("wikipedia", "Busca um resumo curto na Wikipédia sobre um assunto.",
       {"assunto": P("string", "Assunto")}, ["assunto"])
def wikipedia(assunto: str):
    r = _session.get("https://pt.wikipedia.org/api/rest_v1/page/summary/" + urllib.parse.quote(assunto.replace(" ", "_")),
                     timeout=8)
    if r.status_code != 200:
        return f"Não achei {assunto} na Wikipédia."
    txt = r.json().get("extract", "")
    frases = re.split(r"(?<=[.!?])\s", txt)
    return " ".join(frases[:3])


def hoje_iso() -> str:
    return date.today().isoformat()
