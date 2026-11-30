"""WebSocket: autenticação, presença online/offline, ciclo do comando, fila offline e reconexão."""
import pytest
from starlette.websockets import WebSocketDisconnect

from conftest import device_ws, drain


def _devices(client, admin):
    return {d["id"]: d for d in client.get("/api/state", headers=admin).json()["devices"]}


def test_device_without_valid_token_is_rejected(client, fleet):
    for headers in ({}, {"Authorization": "Bearer token-invalido"}, {"Authorization": "Basic abc"}):
        with pytest.raises(WebSocketDisconnect):
            with client.websocket_connect("/ws/device", headers=headers):
                pass


def test_admin_token_cannot_connect_as_device(client, admin):
    with pytest.raises(WebSocketDisconnect):
        with client.websocket_connect("/ws/device", headers=admin):
            pass


def test_device_token_is_not_an_admin_token(client, fleet):
    assert client.get("/api/state", headers=fleet["pc"]["headers"]).status_code == 401


def test_online_offline_presence(client, admin, fleet):
    assert all(not d["online"] for d in _devices(client, admin).values())
    with device_ws(client, fleet["pc"]) as ws:
        drain(ws)
        devs = _devices(client, admin)
        assert devs["pc"]["online"] is True and devs[fleet["poco"]["id"]]["online"] is False
    devs = _devices(client, admin)
    assert devs["pc"]["online"] is False and devs["pc"]["last_seen"] is not None


def test_heartbeat_ping_pong(client, fleet):
    with device_ws(client, fleet["pc"]) as ws:
        ws.send_json({"type": "ping"})
        assert ws.receive_json()["type"] == "pong"


def test_silent_device_is_dropped_after_heartbeat_timeout(make_settings, make_client, pair_device, admin):
    client = make_client(make_settings(heartbeat_timeout=0.4))
    dev = pair_device("PC", client_=client)
    with device_ws(client, dev) as ws:
        with pytest.raises(WebSocketDisconnect) as exc:
            ws.receive_json()  # nenhum ping: o Core encerra a conexão
        assert exc.value.code == 4408
    assert _devices(client, admin)["pc"]["online"] is False


def test_garbage_messages_do_not_break_the_connection(client, fleet):
    with device_ws(client, fleet["pc"]) as ws:
        ws.send_text("isto não é json")
        ws.send_text("[1,2,3]")
        ws.send_json({"type": "desconhecido"})
        assert drain(ws) == []


def test_oversized_message_closes_connection(client, fleet):
    with device_ws(client, fleet["pc"]) as ws:
        ws.send_text("x" * 70_000)
        with pytest.raises(WebSocketDisconnect) as exc:
            ws.receive_json()
        assert exc.value.code == 1009


def test_second_connection_replaces_the_first(client, admin, fleet):
    with device_ws(client, fleet["pc"]) as old:
        with device_ws(client, fleet["pc"]) as new:
            with pytest.raises(WebSocketDisconnect) as exc:
                old.receive_json()
            assert exc.value.code == 4000
            assert drain(new) == [] and _devices(client, admin)["pc"]["online"] is True
        # a conexão antiga ter caído não pode derrubar o status da nova


def test_full_command_lifecycle(client, admin, fleet):
    with device_ws(client, fleet["pc"]) as ws:
        drain(ws)
        cmd = client.post("/api/commands", headers=admin, json={"text": "JARVIS, abra meu projeto no computador."}).json()
        assert cmd["status"] == "sent" and cmd["target"] == "pc" and cmd["action"] == "open_project"
        msg = ws.receive_json()
        assert msg["type"] == "command" and msg["id"] == cmd["id"] and msg["params"] == {"project": "default"}
        assert len(msg["sig"]) == 64
        ws.send_json({"type": "ack", "id": msg["id"]})
        drain(ws)
        assert client.get("/api/state", headers=admin).json()["commands"][0]["status"] == "acked"
        ws.send_json({"type": "result", "id": msg["id"], "ok": True, "detail": "Pasta aberta"})
        drain(ws)
        final = client.get("/api/state", headers=admin).json()["commands"][0]
        assert final["status"] == "done" and final["result"] == {"ok": True, "detail": "Pasta aberta"}


def test_failed_result_is_reported_as_failed(client, admin, fleet):
    with device_ws(client, fleet["pc"]) as ws:
        drain(ws)
        cmd = client.post("/api/commands", headers=admin, json={"text": "abra meu projeto"}).json()
        ws.receive_json()
        ws.send_json({"type": "result", "id": cmd["id"], "ok": False, "detail": "Pasta inexistente"})
        drain(ws)
        final = client.get("/api/state", headers=admin).json()["commands"][0]
        assert final["status"] == "failed" and final["result"]["detail"] == "Pasta inexistente"


def test_offline_device_gets_queued_commands_on_connect(client, admin, fleet):
    """Fila de comandos + reconexão: o que foi pedido offline chega, em ordem, ao reconectar."""
    first = client.post("/api/commands", headers=admin, json={"text": "bloqueie a tela"}).json()
    second = client.post("/api/commands", headers=admin, json={"text": "abra meu projeto"}).json()
    assert first["status"] == second["status"] == "queued"
    assert _devices(client, admin)["pc"]["queued"] == 2
    with device_ws(client, fleet["pc"]) as ws:
        got = drain(ws)
        assert [m["id"] for m in got] == [first["id"], second["id"]]
        assert _devices(client, admin)["pc"]["queued"] == 2  # enviados, ainda sem resultado


def test_unacked_command_is_resent_after_reconnect_with_same_signature(client, admin, fleet):
    with device_ws(client, fleet["pc"]) as ws:
        drain(ws)
        cmd = client.post("/api/commands", headers=admin, json={"text": "bloqueie a tela"}).json()
        original = ws.receive_json()
    # conexão caiu sem ack; ao reconectar o Core reenvia o mesmo comando (o agente deduplica por id)
    with device_ws(client, fleet["pc"]) as ws:
        again = drain(ws)
        assert len(again) == 1 and again[0]["id"] == cmd["id"] and again[0]["sig"] == original["sig"]
        ws.send_json({"type": "result", "id": cmd["id"], "ok": True, "detail": "ok"})
        drain(ws)
    with device_ws(client, fleet["pc"]) as ws:
        assert drain(ws) == []  # já concluído: nada de reenvio


def test_commands_only_go_to_their_target(client, admin, fleet):
    with device_ws(client, fleet["pc"]) as pc, device_ws(client, fleet["poco"]) as poco:
        drain(pc), drain(poco)
        client.post("/api/commands", headers=admin, json={"text": "mande uma notificação no poco dizendo oi"})
        assert [m["action"] for m in drain(poco)] == ["notify"]
        assert drain(pc) == []


def test_device_cannot_answer_for_another_device(client, admin, fleet):
    with device_ws(client, fleet["pc"]) as pc, device_ws(client, fleet["poco"]) as poco:
        drain(pc), drain(poco)
        cmd = client.post("/api/commands", headers=admin, json={"text": "mande uma notificação no poco dizendo oi"}).json()
        drain(poco)
        pc.send_json({"type": "ack", "id": cmd["id"]})
        pc.send_json({"type": "result", "id": cmd["id"], "ok": True, "detail": "forjado"})
        drain(pc)
        assert client.get("/api/state", headers=admin).json()["commands"][0]["status"] == "sent"


def test_result_for_unknown_or_unsent_command_is_ignored(client, admin, fleet):
    cmd = client.post("/api/commands", headers=admin, json={"text": "bloqueie a tela"}).json()  # na fila (offline)
    with device_ws(client, fleet["pc"], hello=False) as ws:  # sem hello: nada foi entregue ainda
        ws.send_json({"type": "result", "id": cmd["id"], "ok": True, "detail": "forjado"})
        ws.send_json({"type": "result", "id": "inexistente", "ok": True, "detail": "x"})
        drain(ws)
        assert client.get("/api/state", headers=admin).json()["commands"][0]["status"] == "queued"


def test_result_is_final_and_cannot_be_overwritten(client, admin, fleet):
    with device_ws(client, fleet["pc"]) as ws:
        drain(ws)
        cmd = client.post("/api/commands", headers=admin, json={"text": "bloqueie a tela"}).json()
        ws.receive_json()
        ws.send_json({"type": "result", "id": cmd["id"], "ok": False, "detail": "falhou"})
        ws.send_json({"type": "result", "id": cmd["id"], "ok": True, "detail": "agora deu certo?"})
        drain(ws)
        assert client.get("/api/state", headers=admin).json()["commands"][0]["status"] == "failed"


def test_hello_capabilities_are_filtered_by_platform(client, admin, fleet):
    with device_ws(client, fleet["poco"], hello=False) as ws:
        ws.send_json({"type": "hello", "capabilities": ["notify", "shutdown_pc", "inventada"]})
        drain(ws)
        assert _devices(client, admin)[fleet["poco"]["id"]]["capabilities"] == ["notify"]


# ------------------------------------------------------------------ painel
def _panel(client, token):
    return client.websocket_connect("/ws/panel", subprotocols=["jarvis.auth.v1", f"jarvis.key.{token}"])


def test_panel_requires_admin_token(client, fleet):
    for protos in ([], ["jarvis.auth.v1"], ["jarvis.auth.v1", "jarvis.key.errado"],
                   ["jarvis.key.test-admin-token-0123456789"],
                   ["jarvis.auth.v1", f"jarvis.key.{fleet['pc']['token']}"]):
        with pytest.raises(WebSocketDisconnect):
            with client.websocket_connect("/ws/panel", subprotocols=protos):
                pass


def test_panel_receives_snapshot_and_live_updates(client, admin, fleet):
    with _panel(client, "test-admin-token-0123456789") as panel:
        snap = panel.receive_json()
        assert snap["type"] == "state"
        assert [d["id"] for d in snap["devices"]] == [fleet[k]["id"] for k in ("pc", "poco", "s20")]
        with device_ws(client, fleet["pc"]) as ws:
            seen_online = False
            for _ in range(5):
                msg = panel.receive_json()
                if {d["id"]: d["online"] for d in msg["devices"]}["pc"]:
                    seen_online = True
                    break
            assert seen_online
            drain(ws)
            client.post("/api/commands", headers=admin, json={"text": "bloqueie a tela"})
            statuses = []
            for _ in range(5):
                msg = panel.receive_json()
                statuses.append(msg["commands"][0]["status"] if msg["commands"] else None)
                if statuses[-1] == "sent":
                    break
            assert "sent" in statuses


def test_command_carries_the_exact_signed_text(client, admin, fleet):
    """Clientes que não são Python (app Android) verificam o HMAC sobre `canon`, sem reproduzir o JSON do Python."""
    import json
    from jarvis_security import sign, signing_key_from_token
    with device_ws(client, fleet["pc"]) as ws:
        drain(ws)
        client.post("/api/commands", headers=admin, json={"text": "abra o bloco de notas no computador"})
        msg = [m for m in drain(ws) if m["type"] == "command"][0]
    signed = json.loads(msg["canon"])
    assert signed["id"] == msg["id"] and signed["device"] == fleet["pc"]["id"]
    assert signed["action"] == msg["action"] and signed["params"] == msg["params"]
    assert signed["issued_at"] == msg["issued_at"] and signed["expires_at"] == msg["expires_at"]
    assert msg["sig"] == sign(signing_key_from_token(fleet["pc"]["token"]), signed)
    import hashlib, hmac
    key = signing_key_from_token(fleet["pc"]["token"])
    assert hmac.new(key, msg["canon"].encode("utf-8"), hashlib.sha256).hexdigest() == msg["sig"]


def test_phone_can_request_a_command_for_the_pc(client, admin, fleet):
    """O celular (por voz) pede algo para o PC: o Core interpreta, entrega ao PC e responde ao celular."""
    with device_ws(client, fleet["pc"]) as pc, device_ws(client, fleet["poco"]) as phone:
        drain(pc), drain(phone)
        phone.send_json({"type": "request", "rid": "r1", "text": "abra o bloco de notas no computador"})
        reply = phone.receive_json()
        assert reply["type"] == "request_result" and reply["rid"] == "r1" and reply["ok"] is True
        assert reply["status"] in ("queued", "sent") and reply["target_name"] == "PC"
        cmd = [m for m in drain(pc) if m["type"] == "command"][0]
        assert cmd["action"] == "open_app" and cmd["params"] == {"app": "bloco de notas"}
    cmd_state = [c for c in client.get("/api/state", headers=admin).json()["commands"] if c["id"] == reply["id"]][0]
    assert cmd_state["origin"] == fleet["poco"]["id"]


def test_phone_cannot_confirm_sensitive_actions(client, admin, fleet):
    with device_ws(client, fleet["pc"]) as pc, device_ws(client, fleet["poco"]) as phone:
        drain(pc), drain(phone)
        phone.send_json({"type": "request", "rid": "r2", "text": "desligue o computador"})
        reply = phone.receive_json()
        assert reply["status"] == "pending_confirmation" and "confirme no PC" in reply["detail"]
        assert [m for m in drain(pc) if m["type"] == "command"] == []  # nada foi enviado ao PC


def test_phone_request_errors_and_rate_limit(client, admin, fleet):
    with device_ws(client, fleet["poco"]) as phone:
        drain(phone)
        phone.send_json({"type": "request", "rid": "x", "text": 5})
        assert phone.receive_json()["detail"] == "Pedido vazio."
        phone.send_json({"type": "request", "rid": "y", "text": "faça uma coisa impossível"})
        assert phone.receive_json()["ok"] is False
        last = None
        for i in range(25):
            phone.send_json({"type": "request", "rid": str(i), "text": "diga oi"})
            last = phone.receive_json()
        assert last["ok"] is False and "Muitos pedidos" in last["detail"]
