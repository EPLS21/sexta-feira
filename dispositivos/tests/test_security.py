"""Segurança: criptografia de assinatura, validação do catálogo, injeção e isolamento."""
import sqlite3

import pytest

from jarvis_protocol import ActionError, CATALOG, actions_for_kind, command_sig_fields, summarize, validate
from jarvis_security import (hash_token, new_pairing_code, new_token, normalize_pairing_code, sign,
                             signing_key_from_hash, signing_key_from_token, tokens_equal, verify)


def test_tokens_are_random_and_long():
    assert len({new_token() for _ in range(50)}) == 50 and len(new_token()) >= 40
    assert len({new_pairing_code() for _ in range(200)}) > 190


def test_pairing_code_normalization():
    assert normalize_pairing_code("abcd-efgh") == "ABCD-EFGH"
    assert normalize_pairing_code(" abcd efgh ") == "ABCD-EFGH"
    for bad in ("", "ABC", "ABCD-EFG0", "ABCD-EFGHI", None, 12345678):
        assert normalize_pairing_code(bad) == ""


def test_device_and_core_derive_the_same_signing_key():
    token = new_token()
    assert signing_key_from_token(token) == signing_key_from_hash(hash_token(token))
    assert signing_key_from_token(token) != signing_key_from_token(new_token())


def test_signature_detects_any_tampering():
    key = signing_key_from_token("t")
    fields = command_sig_fields("c1", "pc", "open_app", {"app": "chrome"}, 100.0, 200.0)
    sig = sign(key, fields)
    assert verify(key, fields, sig)
    tampered = [
        {**fields, "id": "c2"}, {**fields, "device": "poco"}, {**fields, "action": "shutdown_pc"},
        {**fields, "params": {"app": "cmd"}}, {**fields, "params": {"app": "chrome", "x": "1"}},
        {**fields, "issued_at": 101.0}, {**fields, "expires_at": 9999.0},
    ]
    assert not any(verify(key, f, sig) for f in tampered)
    assert not verify(signing_key_from_token("outro"), fields, sig)
    assert not verify(key, fields, "") and not verify(key, fields, None) and not verify(key, fields, sig[:-1] + "0")


def test_tokens_equal_is_exact():
    assert tokens_equal("abc", "abc") and not tokens_equal("abc", "abd") and not tokens_equal("abc", "abcd")


def test_catalog_marks_dangerous_actions_as_sensitive():
    assert {a.name for a in CATALOG.values() if a.sensitive} == {"close_window", "close_all_windows", "shutdown_pc"}
    assert "shutdown_pc" not in actions_for_kind("android")


@pytest.mark.parametrize("action,params", [
    ("rm_rf", {}), ("", {}), (None, {}), (["open_app"], {}), ("OPEN_APP", {"app": "x"}),
    ("open_app", {"app": "x", "extra": "y"}), ("open_app", {}), ("open_app", {"app": ""}), ("open_app", {"app": "   "}),
    ("open_app", {"app": 5}), ("open_app", {"app": ["a"]}), ("open_app", {"app": "a" * 41}), ("open_app", "x"),
    ("open_app", {"app": "a\x00b"}), ("open_app", {"app": "a\nb"}), ("open_app", {"app": "a\x1b[0m"}),
    ("window", {"op": "format"}), ("window", {}), ("search_files", {"query": "a"}), ("notify", {"text": "x" * 201}),
    ("close_window", {"x": "1"}),
])
def test_invalid_actions_and_params_are_refused(action, params):
    with pytest.raises(ActionError):
        validate(action, params)


def test_validate_cleans_and_applies_defaults():
    assert validate("open_project", None) == {"project": "default"}
    assert validate("open_project", {"project": "  jarvis  "}) == {"project": "jarvis"}
    assert validate("window", {"op": "minimize_all"}) == {"op": "minimize_all"}
    assert validate("lock_screen", {}) == {}


def test_summaries_are_human_readable():
    assert summarize("open_app", {"app": "chrome"}) == "Abrir aplicativo «chrome»"
    assert summarize("shutdown_pc", {}) == "Desligar o computador"
    assert summarize(None, None) == "—"


def test_sql_injection_text_is_inert(client, admin, fleet, settings):
    evil = "'; DROP TABLE commands; --"
    cmd = client.post("/api/commands", headers=admin, json={"text": evil}).json()
    assert cmd["status"] == "rejected" and cmd["text"] == evil
    count = sqlite3.connect(settings.db_path).execute("SELECT COUNT(*) FROM commands").fetchone()[0]
    assert count == 1


def test_hostile_device_name_is_stored_as_plain_text(pair_device, client, admin):
    pair_device("<img src=x onerror=alert(1)>", "android")
    names = [d["name"] for d in client.get("/api/state", headers=admin).json()["devices"]]
    assert names == ["<img src=x onerror=alert(1)>"]  # o painel só usa textContent (ver test_ui)


def test_command_text_with_shell_metacharacters_never_becomes_a_command(client, admin, fleet):
    cmd = client.post("/api/commands", headers=admin,
                      json={"text": "abra o chrome no pc & del /f /q C:\\*.* | calc"}).json()
    # vira, no máximo, um nome de aplicativo (texto inerte): o agente só abre nomes da própria lista permitida
    assert cmd["action"] == "open_app" and cmd["params"]["app"].startswith("chrome")
    assert set(cmd["params"]) == {"app"}
