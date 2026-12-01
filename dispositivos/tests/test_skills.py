"""Funções do dia a dia (2.3): entender os pedidos e as respostas da própria Sexta-Feira."""
import asyncio
import json
from datetime import datetime

import pytest

from jarvis_core import skills
from jarvis_core.skills import Skills, SkillError, parse
from jarvis_protocol import fold, validate
from conftest import device_ws, drain

NO_NET = {"youtube_lookup": lambda q: None}


def p(text, **ctx):
    folded = " ".join(fold(text).split()).strip(" .!?")
    orig = " ".join(text.split()).strip(" .!?")
    hit = parse(folded, orig, {**NO_NET, **ctx})
    if hit:
        validate(*hit)   # tudo que sai daqui é aceito pelo catálogo
    return hit


@pytest.mark.parametrize("text,expected", [
    ("aumenta o som", ("volume", {"op": "up"})),
    ("mais baixo", ("volume", {"op": "down"})),
    ("volume em 40", ("volume", {"op": "set", "level": "40"})),
    ("volume no máximo", ("volume", {"op": "set", "level": "100"})),
    ("silencia o pc", ("volume", {"op": "mute"})),
    ("pausa", ("media", {"op": "play_pause"})),
    ("próxima música", ("media", {"op": "next"})),
    ("que horas são", ("tell_time", {"what": "time"})),
    ("que dia é hoje", ("tell_time", {"what": "date"})),
    ("quantos dias faltam pro Natal", ("countdown", {"event": "natal"})),
    ("cara ou coroa", ("chance", {"kind": "coin"})),
    ("joga um dado", ("chance", {"kind": "dice", "hi": "6"})),
    ("sorteia um número de 1 a 50", ("chance", {"kind": "number", "lo": "1", "hi": "50"})),
    ("conta uma piada", ("fun", {"kind": "joke"})),
    ("vai chover hoje?", ("weather", {"city": "aqui", "when": "today", "rain": "yes"})),
    ("como está o clima em Curitiba", ("weather", {"city": "Curitiba", "when": "today"})),
    ("quanto está o dólar", ("quote", {"currency": "USD"})),
    ("cotação do bitcoin", ("quote", {"currency": "BTC"})),
    ("anota que a reunião é sexta", ("note_add", {"text": "a reunião é sexta"})),
    ("mostra minhas notas", ("notes_list", {})),
    ("timer de 10 minutos", ("timer", {"minutes": "10", "label": "Timer"})),
    ("timer de 5 minutos para a pizza", ("timer", {"minutes": "5", "label": "a pizza"})),
    ("modo foco", ("timer", {"minutes": "25", "label": "Foco"})),
    ("me lembra de ligar pro cliente em 30 minutos", ("remind", {"text": "ligar pro cliente", "seconds": "1800"})),
    ("me lembra de tomar remédio às 15h", ("remind", {"text": "tomar remédio", "at": "15:00"})),
    ("me lembra de buscar o pão às 7:30", ("remind", {"text": "buscar o pão", "at": "07:30"})),
    ("como está meu PC", ("pc_status", {})),
    ("meu computador está lento", ("pc_status", {})),
    ("gera uma senha de 20", ("gen_password", {"length": "20"})),
    ("suspende o computador", ("sleep_pc", {})),
    ("cancela os timers", ("timers_cancel", {})),
])
def test_understands_everyday_requests(text, expected):
    assert p(text) == expected


def test_music_goes_to_the_chosen_service():
    a, prm = p("toca Linkin Park", music_provider="spotify")
    assert a == "open_url" and prm["url"] == "https://open.spotify.com/search/Linkin%20Park"
    a, prm = p("toca Linkin Park no deezer", music_provider="spotify")
    assert "deezer.com" in prm["url"]
    # YouTube Music: já abre tocando o primeiro resultado
    a, prm = p("toca Chase Atlantic", music_provider="youtube_music", youtube_lookup=lambda q: "abcdefghijk")
    assert prm["url"] == "https://music.youtube.com/watch?v=abcdefghijk"


def test_youtube_search_and_sites():
    _, prm = p("abre um vídeo do Cariani no YouTube", youtube_lookup=lambda q: "ZZZZZZZZZZZ")
    assert prm["url"] == "https://www.youtube.com/watch?v=ZZZZZZZZZZZ"
    assert p("pesquisa receita de bolo de cenoura")[1]["url"].startswith("https://www.google.com/search?q=receita")
    assert p("abre o youtube") == ("open_url", {"url": "https://www.youtube.com/", "title": "YouTube"})
    assert p("abre o bloco de notas") is None           # continua sendo app do PC
    assert p("pesquisa arquivos do relatório") is None  # continua sendo busca de arquivos


def test_taught_shortcuts_and_snippets():
    ctx = {"shortcuts": {"painel da tv": {"kind": "site", "target": "https://tv.local.test/", "label": "Painel da TV"},
                         "projetos": {"kind": "folder", "target": "D:\\Projetos", "label": "Projetos"}},
           "snippets": {"pix": "123.456.789-00"}}
    assert p("abre o painel da tv", **ctx) == ("open_url", {"url": "https://tv.local.test/", "title": "Painel da TV"})
    assert p("abre projetos", **ctx) == ("open_folder", {"path": "D:\\Projetos", "name": "Projetos"})
    assert p("copia meu pix", **ctx) == ("copy_text", {"text": "123.456.789-00", "name": "pix"})
    assert p("copia meu email", **ctx) is None


class FakeCenter:
    def __init__(self):
        self.kv = {}

    def _kv_get(self, k):
        return self.kv.get(k)

    def _kv_set(self, k, v):
        self.kv[k] = v

    def prefs(self):
        return {"city": "São Paulo", "water_every": 0, "stretch_every": 0}


def run(sk, action, **params):
    return asyncio.run(sk.run(action, params, "teste"))


def test_answers_time_countdown_and_chance():
    t = datetime(2026, 12, 1, 15, 7).timestamp()
    sk = Skills(FakeCenter(), clock=lambda: t)
    assert run(sk, "tell_time", what="time") == "São 15h07."
    assert run(sk, "tell_time", what="date") == "Hoje é terça-feira, 1 de dezembro de 2026."
    assert run(sk, "countdown", event="natal") == "Faltam 24 dias para natal."
    assert run(sk, "countdown", event="dia 01/12") == "É hoje! Dia 01/12 é hoje."
    with pytest.raises(SkillError):
        run(sk, "countdown", event="aniversário do vizinho")
    assert run(sk, "chance", kind="coin") in ("Deu cara!", "Deu coroa!")
    assert "Sorteei o número" in run(sk, "chance", kind="number", lo="1", hi="3")
    assert "Eu escolhi" in run(sk, "chance", kind="rps", pick="pedra")


def test_weather_and_quote_use_the_internet_safely():
    def fetch(url):
        if "geocoding" in url:
            return {"results": [{"name": "Curitiba", "latitude": -25.4, "longitude": -49.3}]}
        if "forecast" in url:
            return {"current": {"temperature_2m": 18.4, "weather_code": 3},
                    "daily": {"temperature_2m_max": [22.1, 25], "temperature_2m_min": [12.8, 14],
                              "precipitation_probability_max": [70, 10], "weather_code": [61, 1]}}
        return {"USDBRL": {"bid": "5.4321", "pctChange": "0.35"}}
    sk = Skills(FakeCenter(), fetch=fetch)
    assert run(sk, "weather", city="Curitiba") == ("Agora em Curitiba: 18°, nublado. Hoje: máxima de 22° e mínima de "
                                                   "13°, chance de chuva de 70%.")
    assert run(sk, "weather", city="Curitiba", rain="yes").startswith("Sim, leve o guarda-chuva")
    assert "Amanhã em Curitiba: quase sem nuvens" in run(sk, "weather", city="Curitiba", when="tomorrow")
    assert run(sk, "quote", currency="USD") == "O dólar está em R$ 5,43, subindo 0,35% hoje."

    def offline(url):
        raise OSError("sem rede")
    with pytest.raises(SkillError, match="internet"):
        run(Skills(FakeCenter(), fetch=offline), "quote", currency="USD")


def test_timers_reminders_and_notes():
    now = [datetime(2026, 12, 1, 15, 0).timestamp()]
    sk = Skills(FakeCenter(), clock=lambda: now[0])
    assert run(sk, "timer", minutes="10", label="Timer") == "Timer de 10 minutos começou."
    assert "16h00" in run(sk, "remind", text="ligar pro cliente", at="16:00")
    assert "amanhã" in run(sk, "remind", text="acordar", at="07:00")
    run(sk, "note_add", text="comprar pão")
    listing = run(sk, "notes_list")
    assert "comprar pão" in listing and "ligar pro cliente às 16h00" in listing
    assert sk.due() == []
    now[0] += 601
    fired = sk.due()
    assert [r["kind"] for r in fired] == ["timer"] and sk.due() == []
    assert run(sk, "timers_cancel") == "Cancelei 2 timer(s)/lembrete(s)."


def test_core_answers_without_any_device(client, admin, fleet):
    r = client.post("/api/commands", headers=admin, json={"text": "cara ou coroa"}).json()
    assert r["status"] == "done" and r["result"]["detail"] in ("Deu cara!", "Deu coroa!") and r["target"] is None
    r = client.post("/api/commands", headers=admin, json={"text": "volume em 30"}).json()
    assert r["action"] == "volume" and r["target"] == fleet["pc"]["id"] and r["summary"] == "Volume em 30%"


def test_timer_fires_on_pc_and_phone(client, admin, fleet, clock):
    pc, poco = fleet["pc"], fleet["poco"]
    client.post("/api/commands", headers=admin, json={"text": "timer de 1 minuto"})
    with device_ws(client, pc) as ws_pc, device_ws(client, poco) as ws_poco:
        drain(ws_pc); drain(ws_poco)
        clock.advance(61)
        drain(ws_pc); drain(ws_poco)   # os aparelhos seguem conversando (batimento)
        assert client.portal.call(client.app.state.center.tick_reminders) is True
        got_pc = [m for m in drain(ws_pc) if m["type"] == "command"]
        got_poco = [m for m in drain(ws_poco) if m["type"] == "command"]
    assert {m["action"] for m in got_pc} == {"notify", "speak"}
    assert [m["action"] for m in got_poco] == ["notify"] and "Acabou o tempo" in got_poco[0]["params"]["text"]


def test_shared_settings_validate_shortcuts_and_snippets(client, admin):
    ok = client.post("/api/settings", headers=admin, json={
        "music_provider": "spotify", "city": "Curitiba", "water_every": 60,
        "shortcuts": {"Painel da TV": {"kind": "site", "target": "tv.exemplo.com", "label": "Painel da TV"}},
        "snippets": {"meu pix": "chave-pix"}})
    assert ok.status_code == 200, ok.text
    st = ok.json()
    assert st["shortcuts"]["painel da tv"]["target"] == "https://tv.exemplo.com"
    assert st["snippets"] == {"pix": "chave-pix"}
    bad = [{"music_provider": "napster"}, {"water_every": 999},
           {"shortcuts": {"x": {"kind": "site", "target": "javascript:alert(1)"}}},
           {"shortcuts": {"x": {"kind": "folder", "target": "../../etc"}}},
           {"shortcuts": {"x": {"kind": "app", "target": "cmd.exe"}}}]
    for body in bad:
        assert client.post("/api/settings", headers=admin, json=body).status_code == 400, body
    r = client.post("/api/commands", headers=admin, json={"text": "copia meu pix"}).json()
    assert r["action"] == "copy_text" and r["params"]["text"] == "chave-pix"
