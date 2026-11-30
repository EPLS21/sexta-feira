"""Primitivas de segurança do JARVIS: tokens, hashes e assinatura de comandos.

- Tokens de dispositivo são aleatórios (256 bits) e só o hash SHA-256 é guardado no Core.
- Cada comando enviado a um dispositivo é assinado com HMAC-SHA256. A chave de assinatura é
  derivada do hash do token, então o dispositivo (que conhece o token) e o Core (que conhece o
  hash) chegam à mesma chave sem trafegar segredo adicional.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import secrets

_PAIR_ALPHABET = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"  # sem 0/O/1/I/L para evitar confusão
_SIGN_CONTEXT = b"jarvis-cmd-v1"


def new_token() -> str:
    return secrets.token_urlsafe(32)


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def tokens_equal(a: str, b: str) -> bool:
    return hmac.compare_digest(a.encode("utf-8"), b.encode("utf-8"))


def new_pairing_code() -> str:
    raw = "".join(secrets.choice(_PAIR_ALPHABET) for _ in range(8))
    return f"{raw[:4]}-{raw[4:]}"


def normalize_pairing_code(code: str) -> str:
    """Devolve 'XXXX-XXXX' ou '' se o formato for inválido."""
    raw = "".join(ch for ch in str(code).upper() if ch not in "- \t")
    if len(raw) != 8 or any(ch not in _PAIR_ALPHABET for ch in raw):
        return ""
    return f"{raw[:4]}-{raw[4:]}"


def signing_key_from_hash(token_hash: str) -> bytes:
    return hmac.new(token_hash.encode("utf-8"), _SIGN_CONTEXT, hashlib.sha256).digest()


def signing_key_from_token(token: str) -> bytes:
    return signing_key_from_hash(hash_token(token))


def _canonical(fields: dict) -> bytes:
    return json.dumps(fields, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def canonical_text(fields: dict) -> str:
    """Texto exato coberto pela assinatura (clientes não-Python verificam o HMAC sobre ele)."""
    return _canonical(fields).decode("utf-8")


def sign(key: bytes, fields: dict) -> str:
    return hmac.new(key, _canonical(fields), hashlib.sha256).hexdigest()


def verify(key: bytes, fields: dict, signature: str) -> bool:
    if not isinstance(signature, str):
        return False
    return hmac.compare_digest(sign(key, fields), signature)
