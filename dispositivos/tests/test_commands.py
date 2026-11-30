"""Interpretação de pedidos em português, escolha do dispositivo, confirmação, expiração e emergência."""
import asyncio

import pytest

from conftest import device_ws, drain
from jarvis_core.interpreter import Interpreter
from jarvis_protocol import actions_for_kind

PC = actions_for_kind("windows")
PHONE = actions_for_kind("android")
DEVICES = [
    {"id": "pc", "name": "PC", "kind": "windows", "aliases": ["computador"], "capabilities": PC, "online": True},
    {"id": "poco", "name": "POCO F7", "kind": "android", "aliases": [], "capabilities": PHONE, "online": True},
    {"id": "s20-fe", "name": "S20 FE", "kind": "android", "aliases": [], "capabilities": PHONE, "online": False},
]


def interpret(text, devices=DEVICES, target=None):
    return asyncio.run(Interpreter(None).interpret(text, devices, explicit_target=target))


@pytest.mark.parametrize("text,action,params,target", [
    ("JARVIS, abra meu projeto no computador.", "open_project", {"project": "default"}, "pc"),
    ("jarvis abra meu projeto", "open_project", {"project": "default"}, "pc"),
    ("Abra o projeto Jarvis no PC por favor", "open_project", {"project": "Jarvis"}, "pc"),
    ("abra o Chrome no computador", "open_app", {"app": "Chrome"}, "pc"),
    ("abra o aplicativo bloco de notas no pc", "open_app", {"app": "bloco de notas"}, "pc"),
    ("pesquise documentos sobre contrato no computador", "search_files", {"query": "contrato"}, "pc"),
    ("procure o arquivo relatório final", "search_files", {"query": "relatório final"}, "pc"),
    ("abra o arquivo orçamento 2026", "open_file", {"file": "orçamento 2026"}, "pc"),
    ("minimize todas as janelas", "window", {"op": "minimize_all"}, "pc"),
    ("mostre a área de trabalho", "window", {"op": "minimize_all"}, "pc"),
    ("alterne de janela", "window", {"op": "switch_next"}, "pc"),
    ("maximize a janela", "window", {"op": "maximize_active"}, "pc"),
    ("minimize a janela ativa", "window", {"op": "minimize_active"}, "pc"),
    ("feche a janela ativa", "close_window", {}, "pc"),
    ("bloqueie a tela do pc", "lock_screen", {}, "pc"),
    ("bloqueie o computador", "lock_screen", {}, "pc"),
    ("desligue o computador", "shutdown_pc", {}, "pc"),
    ("mande uma notificação no poco dizendo reunião às 15h", "notify", {"text": "reunião às 15h"}, "poco"),
    ("envie um aviso para o S20 com o texto carregue o celular", "notify", {"text": "carregue o celular"}, "s20-fe"),
    ("fale olá, tudo bem? no poco f7", "speak", {"text": "olá, tudo bem?"}, "poco"),
    ("avise no S20 que o carro está pronto", "notify", {"text": "o carro está pronto"}, "s20-fe"),
    ("avise no poco: reunião começou", "notify", {"text": "reunião começou"}, "poco"),
])
def test_portuguese_requests_are_understood(text, action, params, target):
    r = interpret(text)
    assert r.error is None, r.error
    assert (r.action, r.params, r.target) == (action, params, target)


def test_group_alias_with_two_phones_asks_which_one():
    r = interpret("diga bom dia no celular")
    assert r.action == "speak" and r.target is None
    assert r.candidates == ["poco", "s20-fe"] and "Em qual dispositivo?" in r.error


def test_ambiguous_without_mention_asks_which_device():
    r = interpret("abra o chrome")  # PC e os dois celulares abrem aplicativos
    assert r.target is None and set(r.candidates) == {"pc", "poco", "s20-fe"}


def test_unsupported_action_on_mentioned_device_is_refused():
    r = interpret("abra meu projeto no poco")
    assert r.target is None and "POCO F7 não suporta" in r.error


def test_explicit_target_resolves_ambiguity_and_is_checked():
    assert interpret("diga bom dia", target="poco").target == "poco"
    assert "não suporta" in interpret("desligue o computador", target="poco").error
    assert interpret("diga oi", target="fantasma").error == "Dispositivo desconhecido."


def test_unknown_request_is_not_invented():
    r = interpret("faça um café bem forte")
    assert r.action is None and "Não entendi" in r.error


def test_no_device_supports_action():
    only_phones = [d for d in DEVICES if d["kind"] == "android"]
    assert "Nenhum dispositivo pareado suporta" in interpret("bloqueie a tela", only_phones).error


def test_generic_group_without_devices_of_that_kind():
    only_pc = [DEVICES[0]]
    assert "corresponde" in interpret("diga oi no celular", only_pc).error


# ------------------------------------------------------------- fluxo completo
def test_headline_example_goes_to_pc(client, admin, fleet):
    cmd = client.post("/api/commands", headers=admin, json={"text": "JARVIS, abra meu projeto no computador."}).json()
    assert (cmd["action"], cmd["target"], cmd["target_name"], cmd["source"]) == ("open_project", "pc", "PC", "regras")
    assert cmd["summary"] == "Abrir projeto «default»" and cmd["status"] == "queued"


def test_rejected_command_is_recorded_not_queued(client, admin, fleet):
    cmd = client.post("/api/commands", headers=admin, json={"text": "faça um café"}).json()
    assert cmd["status"] == "rejected" and cmd["target"] is None and cmd["result"]["ok"] is False
    assert client.get("/api/state", headers=admin).json()["devices"][0]["queued"] == 0


def test_ambiguous_command_offers_candidates_and_retarget_works(client, admin, fleet):
    cmd = client.post("/api/commands", headers=admin, json={"text": "diga bom dia"}).json()
    ids = {d["id"] for d in fleet.values()}
    poco = fleet["poco"]["id"]
    assert cmd["status"] == "rejected" and set(cmd["result"]["candidates"]) == ids
    again = client.post("/api/commands", headers=admin, json={"text": "diga bom dia", "target": poco}).json()
    assert again["status"] == "queued" and again["target"] == poco


# ------------------------------------------------------- confirmação (sensível)
def test_sensitive_command_waits_for_confirmation_and_is_not_sent(client, admin, fleet):
    with device_ws(client, fleet["pc"]) as ws:
        drain(ws)
        cmd = client.post("/api/commands", headers=admin, json={"text": "desligue o computador"}).json()
        assert cmd["status"] == "pending_confirmation" and cmd["sensitive"] is True
        assert drain(ws) == []  # nada chegou ao PC
        ok = client.post(f"/api/commands/{cmd['id']}/confirm", headers=admin, json={"approve": True}).json()
        assert ok["status"] == "sent"
        msg = ws.receive_json()
        assert msg["action"] == "shutdown_pc" and msg["id"] == cmd["id"]


def test_sensitive_command_denied_is_never_sent(client, admin, fleet):
    with device_ws(client, fleet["pc"]) as ws:
        drain(ws)
        cmd = client.post("/api/commands", headers=admin, json={"text": "feche a janela ativa"}).json()
        denied = client.post(f"/api/commands/{cmd['id']}/confirm", headers=admin, json={"approve": False}).json()
        assert denied["status"] == "cancelled"
        assert drain(ws) == []
        assert client.post(f"/api/commands/{cmd['id']}/confirm", headers=admin, json={"approve": True}).status_code == 409


def test_confirmation_expires(client, admin, fleet, clock):
    cmd = client.post("/api/commands", headers=admin, json={"text": "desligue o computador"}).json()
    clock.advance(301)
    assert client.get("/api/state", headers=admin).json()["commands"][0]["status"] == "expired"
    assert client.post(f"/api/commands/{cmd['id']}/confirm", headers=admin, json={"approve": True}).status_code == 409


def test_confirmed_sensitive_command_does_not_fire_hours_later(client, admin, fleet, clock):
    cmd = client.post("/api/commands", headers=admin, json={"text": "desligue o computador"}).json()
    client.post(f"/api/commands/{cmd['id']}/confirm", headers=admin, json={"approve": True})  # PC offline: fila
    clock.advance(6 * 60)  # PC só volta 6 min depois
    with device_ws(client, fleet["pc"]) as ws:
        assert drain(ws) == []
    final = client.get("/api/state", headers=admin).json()["commands"][0]
    assert final["status"] == "expired"


def test_normal_command_queue_has_24h_ttl(client, admin, fleet, clock):
    client.post("/api/commands", headers=admin, json={"text": "bloqueie a tela"})
    clock.advance(23 * 3600)
    with device_ws(client, fleet["pc"]) as ws:
        assert len(drain(ws)) == 1
    client.post("/api/commands", headers=admin, json={"text": "abra meu projeto"})
    with device_ws(client, fleet["pc"], hello=False):
        pass
    clock.advance(25 * 3600)
    with device_ws(client, fleet["pc"]) as ws:
        assert [m for m in drain(ws) if m["action"] == "open_project"] == []


def test_cancel_only_before_sending(client, admin, fleet):
    queued = client.post("/api/commands", headers=admin, json={"text": "bloqueie a tela"}).json()
    assert client.post(f"/api/commands/{queued['id']}/cancel", headers=admin).json()["status"] == "cancelled"
    with device_ws(client, fleet["pc"]) as ws:
        assert drain(ws) == []  # cancelado: nunca é entregue
        sent = client.post("/api/commands", headers=admin, json={"text": "bloqueie a tela"}).json()
        assert sent["status"] == "sent"
        assert client.post(f"/api/commands/{sent['id']}/cancel", headers=admin).status_code == 409
    assert client.post("/api/commands/inexistente/cancel", headers=admin).status_code == 404


def test_acked_command_without_result_eventually_fails(client, admin, fleet, clock):
    with device_ws(client, fleet["pc"]) as ws:
        drain(ws)
        cmd = client.post("/api/commands", headers=admin, json={"text": "bloqueie a tela"}).json()
        ws.receive_json()
        ws.send_json({"type": "ack", "id": cmd["id"]})
        drain(ws)
        clock.advance(301)
        final = client.get("/api/state", headers=admin).json()["commands"][0]
        assert final["status"] == "failed" and "não informou" in final["result"]["detail"]


# ------------------------------------------------------------------ emergência
def test_emergency_button_cancels_blocks_and_halts_devices(client, admin, fleet):
    with device_ws(client, fleet["pc"]) as ws:
        drain(ws)
        pending = client.post("/api/commands", headers=admin, json={"text": "desligue o computador"}).json()
        queued = client.post("/api/commands", headers=admin, json={"text": "diga oi", "target": fleet["poco"]["id"]}).json()
        assert client.post("/api/emergency", headers=admin).json() == {"panic": True}
        assert [m["type"] for m in drain(ws)] == ["halt"]
        st = client.get("/api/state", headers=admin).json()
        assert st["panic"] is True
        assert {c["id"]: c["status"] for c in st["commands"]}[pending["id"]] == "cancelled"
        assert {c["id"]: c["status"] for c in st["commands"]}[queued["id"]] == "cancelled"
        blocked = client.post("/api/commands", headers=admin, json={"text": "bloqueie a tela"}).json()
        assert blocked["status"] == "rejected" and "emergência" in blocked["result"]["detail"]
        assert drain(ws) == []
        client.post("/api/emergency/clear", headers=admin)
        assert [m["type"] for m in drain(ws)] == ["resume"]
        assert client.post("/api/commands", headers=admin, json={"text": "bloqueie a tela"}).json()["status"] == "sent"


def test_emergency_survives_core_restart(make_settings, make_client, pair_device, admin):
    settings = make_settings()
    first = make_client(settings)
    first.post("/api/emergency", headers=admin)
    second = make_client(settings)
    assert second.get("/health").json()["panic"] is True


def test_emergency_blocks_confirmation_of_pending_sensitive_command(client, admin, fleet):
    cmd = client.post("/api/commands", headers=admin, json={"text": "desligue o computador"}).json()
    client.post("/api/emergency", headers=admin)
    assert client.post(f"/api/commands/{cmd['id']}/confirm", headers=admin, json={"approve": True}).status_code == 409


def test_activity_log_records_events_without_secrets(client, admin, fleet):
    client.post("/api/commands", headers=admin, json={"text": "bloqueie a tela"})
    log = client.get("/api/activity?limit=50", headers=admin).json()["activity"]
    text = "\n".join(row["message"] for row in log)
    assert "pareado" in text and "bloqueie a tela" in text
    assert all(d["token"] not in text for d in fleet.values())
    assert client.get("/api/activity?limit=abc", headers=admin).status_code == 400



def test_close_requests_in_portuguese():
    import asyncio
    from jarvis_core.interpreter import Interpreter
    from jarvis_protocol import actions_for_kind
    devs = [{"id": "pc", "name": "PC", "kind": "windows", "aliases": ["computador", "pc"],
             "capabilities": actions_for_kind("windows")},
            {"id": "poco-f7", "name": "POCO F7", "kind": "android", "aliases": ["poco"], "capabilities": ["notify", "speak"]}]
    run = lambda t, target=None: asyncio.run(Interpreter(None).interpret(t, devs, explicit_target=target))
    for text in ("Fechar todas as páginas do computador", "feche todas as janelas", "fecha tudo",
                 "fechar todos os programas abertos"):
        r = run(text)
        assert r.action == "close_all_windows" and r.target == "pc" and not r.error, text
    r = run("feche o bloco de notas")
    assert r.action == "close_app" and r.params == {"app": "bloco de notas"} and r.target == "pc"
    assert run("feche a janela").action == "close_window"
    r = run("Abrir explorador de arquivos")
    assert r.action == "open_app" and r.params == {"app": "explorador de arquivos"}
    r = run("Abrir explorador de arquivos", target="poco-f7")
    assert r.error and "Automático" in r.error
