import shutil
import sys
from contextlib import contextmanager
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from bootstrap import setup_paths  # noqa: E402

setup_paths()

import pytest  # noqa: E402
from starlette.testclient import TestClient  # noqa: E402

from jarvis_core.app import create_app  # noqa: E402
from jarvis_core.config import Settings  # noqa: E402
from jarvis_protocol import actions_for_kind  # noqa: E402

ADMIN_TOKEN = "test-admin-token-0123456789"


class Clock:
    def __init__(self, start=1_700_000_000.0):
        self.t = start

    def __call__(self):
        return self.t

    def advance(self, seconds):
        self.t += seconds


@pytest.fixture
def clock():
    return Clock()


@pytest.fixture
def project(tmp_path):
    """Cópia do projeto (só o painel) em um diretório temporário, para não sujar o original."""
    shutil.copytree(ROOT / "INTERFACE", tmp_path / "INTERFACE")
    return tmp_path


@pytest.fixture
def make_settings(project):
    def factory(**overrides):
        overrides.setdefault("ai_enabled", False)
        overrides.setdefault("admin_token", ADMIN_TOKEN)
        return Settings.load(project, **overrides)
    return factory


@pytest.fixture
def settings(make_settings):
    return make_settings()


@pytest.fixture
def make_client(clock):
    stack = []

    def factory(settings, **kwargs):
        app = create_app(settings, clock=clock, **kwargs)
        client = TestClient(app)
        client.__enter__()
        stack.append(client)
        return client

    yield factory
    for client in reversed(stack):
        client.__exit__(None, None, None)


@pytest.fixture
def client(settings, make_client):
    return make_client(settings)


@pytest.fixture
def admin():
    return {"Authorization": f"Bearer {ADMIN_TOKEN}"}


@pytest.fixture
def pair_device(client, admin):
    def factory(name="PC", kind="windows", capabilities=None, client_=None):
        c = client_ or client
        code = c.post("/api/pairing", headers=admin).json()["code"]
        caps = actions_for_kind(kind) if capabilities is None else capabilities
        r = c.post("/api/pair", json={"code": code, "name": name, "kind": kind, "capabilities": caps})
        assert r.status_code == 201, r.text
        body = r.json()
        return {"id": body["device_id"], "token": body["token"], "caps": body["capabilities"],
                "headers": {"Authorization": f"Bearer {body['token']}"}}
    return factory


@pytest.fixture
def fleet(pair_device):
    return {"pc": pair_device("PC", "windows"), "poco": pair_device("POCO F7", "android"),
            "s20": pair_device("S20 FE", "android")}


@contextmanager
def device_ws(client, dev, hello=True):
    with client.websocket_connect("/ws/device", headers=dev["headers"]) as ws:
        welcome = ws.receive_json()
        assert welcome["type"] == "welcome" and welcome["device_id"] == dev["id"]
        if hello:
            ws.send_json({"type": "hello", "capabilities": dev["caps"]})
        yield ws


def drain(ws):
    """Barreira: devolve tudo o que o Core enviou antes de responder ao ping."""
    ws.send_json({"type": "ping"})
    out = []
    while True:
        msg = ws.receive_json()
        if msg["type"] == "pong":
            return out
        out.append(msg)
