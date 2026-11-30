"""Inicialização do servidor, painel, autenticação de administrador."""
import json
import os
import shutil
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request

import pytest

from conftest import ROOT
from jarvis_core.config import Settings


def test_health(client):
    body = client.get("/health").json()
    assert body["status"] == "ok" and body["panic"] is False


def test_panel_served_with_security_headers(client):
    r = client.get("/")
    assert r.status_code == 200
    assert "JARVIS DEVICE CENTER" in r.text and "Comando central" in r.text
    assert "default-src 'self'" in r.headers["content-security-policy"]
    assert "script-src 'self'" in r.headers["content-security-policy"]
    assert r.headers["x-frame-options"] == "DENY"
    assert r.headers["x-content-type-options"] == "nosniff"
    assert client.get("/static/app.js").status_code == 200
    assert client.get("/static/app.css").status_code == 200


def test_panel_has_no_inline_script_or_style(client):
    html = client.get("/").text
    assert "<script>" not in html and "style=" not in html  # exigência da CSP


@pytest.mark.parametrize("method,path", [
    ("get", "/api/state"), ("post", "/api/commands"), ("post", "/api/pairing"), ("get", "/api/activity"),
    ("post", "/api/emergency"), ("post", "/api/emergency/clear"), ("delete", "/api/devices/pc"),
    ("post", "/api/commands/abc/confirm"), ("post", "/api/commands/abc/cancel"),
])
def test_admin_endpoints_require_token(client, method, path):
    r = getattr(client, method)(path)
    assert r.status_code == 401
    assert getattr(client, method)(path, headers={"Authorization": "Bearer errado"}).status_code == 401
    assert getattr(client, method)(path, headers={"Authorization": "Basic " + "x"}).status_code == 401


def test_state_is_empty_on_first_start(client, admin):
    st = client.get("/api/state", headers=admin).json()
    assert st["devices"] == [] and st["commands"] == [] and st["panic"] is False
    assert "open_project" in st["actions"]["windows"] and "shutdown_pc" not in st["actions"]["android"]
    assert st["ai"]["enabled"] is False


def test_body_limits_and_bad_json(client, admin):
    big = json.dumps({"text": "a" * 20_000})
    assert client.post("/api/commands", headers=admin, content=big).status_code == 413
    assert client.post("/api/commands", headers=admin, content="{não é json").status_code == 400
    assert client.post("/api/commands", headers=admin, content="[1,2]").status_code == 400
    assert client.post("/api/commands", headers=admin, json={"text": "   "}).status_code == 400
    assert client.post("/api/commands", headers=admin, json={"text": "x" * 501}).status_code == 400


def test_admin_token_is_generated_once_and_reused(tmp_path):
    first = Settings.load(tmp_path).admin_token
    second = Settings.load(tmp_path).admin_token
    assert first == second and len(first) >= 24
    assert (tmp_path / "CONFIG" / "admin_token.txt").read_text().strip() == first


def test_defaults_do_not_expose_server_to_network(tmp_path):
    s = Settings.load(tmp_path)
    assert s.host == "127.0.0.1"


def _free_port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def _http(url, method="GET", token=None, body=None):
    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    req = urllib.request.Request(url, method=method, headers=headers,
                                 data=json.dumps(body).encode() if body is not None else None)
    try:
        with urllib.request.urlopen(req, timeout=5) as resp:
            return resp.status, json.loads(resp.read() or b"{}")
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read() or b"{}")


def test_real_server_process_end_to_end(tmp_path):
    """Sobe o Core como processo real (python -m jarvis_core), com uma cópia do projeto."""
    home = tmp_path / "JARVIS"
    shutil.copytree(ROOT, home, ignore=shutil.ignore_patterns(
        "tests", "LOGS", "MEMORY", "__pycache__", "*.pyc", ".pytest_cache", "admin_token.txt", "pc_device.json"))
    port = _free_port()
    env = {**os.environ, "JARVIS_PORT": str(port), "JARVIS_HOST": "127.0.0.1"}
    env.pop("JARVIS_ADMIN_TOKEN", None)
    proc = subprocess.Popen([sys.executable, "-m", "jarvis_core"], cwd=home / "CORE", env=env,
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    base = f"http://127.0.0.1:{port}"
    try:
        for _ in range(100):
            try:
                if _http(base + "/health")[0] == 200:
                    break
            except (urllib.error.URLError, ConnectionError):
                time.sleep(0.1)
        else:
            proc.terminate()
            pytest.fail("Core não iniciou: " + proc.communicate(timeout=5)[0])
        token = (home / "CONFIG" / "admin_token.txt").read_text().strip()
        assert _http(base + "/api/state")[0] == 401
        status, code = _http(base + "/api/pairing", "POST", token, {})
        assert status == 201
        status, dev = _http(base + "/api/pair", "POST", body={
            "code": code["code"], "name": "PC", "kind": "windows", "capabilities": ["open_project"]})
        assert status == 201 and dev["device_id"] == "pc"
        status, cmd = _http(base + "/api/commands", "POST", token, {"text": "JARVIS, abra meu projeto no computador."})
        assert status == 201 and cmd["status"] == "queued" and cmd["target"] == "pc"  # PC offline: fica na fila
        status, st = _http(base + "/api/state", token=token)
        assert st["devices"][0]["online"] is False and st["devices"][0]["queued"] == 1
        assert (home / "MEMORY" / "jarvis.db").is_file()
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            proc.kill()
