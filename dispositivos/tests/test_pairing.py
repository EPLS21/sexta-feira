"""Pareamento de dispositivos e tokens individuais."""
import hashlib
import json
import re
import sqlite3

import pytest
from starlette.websockets import WebSocketDisconnect

from conftest import device_ws


def test_pairing_code_format_and_payload(client, admin):
    body = client.post("/api/pairing", headers=admin).json()
    assert re.fullmatch(r"[A-Z2-9]{4}-[A-Z2-9]{4}", body["code"])
    assert body["expires_in"] == 300
    payload = json.loads(body["payload"])
    assert payload["code"] == body["code"] and payload["v"] == 1 and payload["url"].startswith("http")


def test_pair_success_returns_individual_token(client, admin):
    code = client.post("/api/pairing", headers=admin).json()["code"]
    r = client.post("/api/pair", json={"code": code, "name": "PC", "kind": "windows",
                                       "capabilities": ["open_project", "lock_screen"]})
    assert r.status_code == 201
    body = r.json()
    assert body["device_id"] == "pc" and len(body["token"]) >= 40
    assert body["capabilities"] == ["lock_screen", "open_project"]


def test_code_is_single_use(client, admin):
    code = client.post("/api/pairing", headers=admin).json()["code"]
    body = {"code": code, "name": "PC", "kind": "windows"}
    assert client.post("/api/pair", json=body).status_code == 201
    second = client.post("/api/pair", json={**body, "name": "Outro"})
    assert second.status_code == 400


def test_code_accepts_lowercase_and_no_dash(client, admin):
    code = client.post("/api/pairing", headers=admin).json()["code"]
    loose = code.replace("-", "").lower()
    assert client.post("/api/pair", json={"code": loose, "name": "PC", "kind": "windows"}).status_code == 201


def test_expired_code_is_refused(client, admin, clock):
    code = client.post("/api/pairing", headers=admin).json()["code"]
    clock.advance(301)
    assert client.post("/api/pair", json={"code": code, "name": "PC", "kind": "windows"}).status_code == 400


def test_pair_brute_force_is_rate_limited(client, admin):
    good = client.post("/api/pairing", headers=admin).json()["code"]
    for _ in range(5):
        assert client.post("/api/pair", json={"code": "AAAA-BBBB", "name": "X", "kind": "windows"}).status_code == 400
    blocked = client.post("/api/pair", json={"code": good, "name": "PC", "kind": "windows"})
    assert blocked.status_code == 429 and "Retry-After" in blocked.headers


def test_rate_limit_window_expires(client, admin, clock):
    for _ in range(5):
        client.post("/api/pair", json={"code": "AAAA-BBBB", "name": "X", "kind": "windows"})
    clock.advance(301)
    good = client.post("/api/pairing", headers=admin).json()["code"]
    assert client.post("/api/pair", json={"code": good, "name": "PC", "kind": "windows"}).status_code == 201


@pytest.mark.parametrize("bad", [
    {"name": "", "kind": "windows"}, {"name": "x" * 41, "kind": "windows"},
    {"name": "PC", "kind": "linux"}, {"name": "PC", "kind": None}, {"name": "A\nB", "kind": "windows"},
])
def test_invalid_pair_requests(client, admin, bad):
    code = client.post("/api/pairing", headers=admin).json()["code"]
    assert client.post("/api/pair", json={"code": code, **bad}).status_code == 400


def test_capabilities_are_limited_by_platform(client, pair_device):
    phone = pair_device("POCO F7", "android", ["open_app", "notify", "shutdown_pc", "close_window", "rm_rf"])
    assert phone["caps"] == ["notify", "open_app"]  # celular não declara ações do Windows nem ações inventadas


def test_duplicate_names_get_unique_ids(pair_device):
    assert [pair_device("PC")["id"], pair_device("PC")["id"]] == ["pc", "pc-2"]


def test_tokens_are_stored_only_as_hashes(client, pair_device, settings):
    dev = pair_device("PC")
    conn = sqlite3.connect(settings.db_path)
    row = conn.execute("SELECT token_hash FROM devices WHERE id='pc'").fetchone()
    assert row[0] == hashlib.sha256(dev["token"].encode()).hexdigest()
    dump = "\n".join(conn.iterdump())
    assert dev["token"] not in dump
    conn.close()


def test_pairing_codes_are_stored_hashed(client, admin, settings):
    code = client.post("/api/pairing", headers=admin).json()["code"]
    dump = "\n".join(sqlite3.connect(settings.db_path).iterdump())
    assert code not in dump and code.replace("-", "") not in dump


def test_each_device_has_its_own_token(fleet):
    tokens = {d["token"] for d in fleet.values()}
    assert len(tokens) == 3


def test_revoked_device_loses_access_and_commands_are_cancelled(client, admin, fleet):
    pc = fleet["pc"]
    cmd = client.post("/api/commands", headers=admin, json={"text": "bloqueie a tela"}).json()
    assert cmd["status"] == "queued"
    assert client.delete("/api/devices/pc", headers=admin).status_code == 200
    state = client.get("/api/state", headers=admin).json()
    assert [d["id"] for d in state["devices"]] == [fleet["poco"]["id"], fleet["s20"]["id"]]
    assert state["commands"][0]["status"] == "cancelled"
    with pytest.raises(WebSocketDisconnect):
        with device_ws(client, pc):
            pass
    assert client.delete("/api/devices/pc", headers=admin).status_code == 404


def test_revoking_an_online_device_drops_its_connection(client, admin, fleet):
    with device_ws(client, fleet["pc"]) as ws:
        assert client.delete("/api/devices/pc", headers=admin).status_code == 200
        with pytest.raises(WebSocketDisconnect) as exc:
            ws.receive_json()
        assert exc.value.code == 4403
