"""CLI do simulador de celular.

  python -m jarvis_phone_sim pair --code XXXX-XXXX --name "POCO F7"
  python -m jarvis_phone_sim run  --name "POCO F7"
"""
from __future__ import annotations

import argparse
import asyncio
import json
import logging
import re
import sys
import unicodedata
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))

from bootstrap import setup_paths  # noqa: E402

setup_paths()

from jarvis_phone_sim.phone import PhoneSimulator  # noqa: E402
from jarvis_protocol import actions_for_kind  # noqa: E402
from jarvis_protocol.client import serve_forever  # noqa: E402

CONFIG_DIR = ROOT / "CONFIG"


def slug(name: str) -> str:
    base = unicodedata.normalize("NFD", name)
    base = "".join(c for c in base if not unicodedata.combining(c)).lower()
    return re.sub(r"[^a-z0-9]+", "-", base).strip("-") or "celular"


def http_post(url: str, payload: dict) -> tuple[int, dict]:
    req = urllib.request.Request(url, data=json.dumps(payload).encode(), method="POST",
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            return resp.status, json.loads(resp.read())
    except urllib.error.HTTPError as exc:
        try:
            return exc.code, json.loads(exc.read())
        except ValueError:
            return exc.code, {"error": f"HTTP {exc.code}"}


def do_pair(core_url: str, code: str, name: str, config_dir: Path, post=http_post, force: bool = False) -> dict:
    target = Path(config_dir) / f"sim_{slug(name)}.json"
    if target.exists() and not force:
        raise SystemExit(f"Já existe {target}. Use --force para parear de novo.")
    status, body = post(core_url.rstrip("/") + "/api/pair",
                        {"code": code, "name": name, "kind": "android", "capabilities": actions_for_kind("android"),
                         "aliases": [slug(name).split("-")[0]]})
    if status != 201:
        raise SystemExit(f"Pareamento recusado: {body.get('error', status)}")
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps({"core_url": core_url.rstrip("/"), "device_id": body["device_id"],
                                  "token": body["token"]}, indent=2), encoding="utf-8")
    try:
        target.chmod(0o600)
    except OSError:
        pass
    return body


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="jarvis_phone_sim")
    sub = parser.add_subparsers(dest="cmd", required=True)
    p_pair = sub.add_parser("pair")
    p_pair.add_argument("--core", default="http://127.0.0.1:8765")
    p_pair.add_argument("--code", required=True)
    p_pair.add_argument("--name", required=True)
    p_pair.add_argument("--force", action="store_true")
    p_run = sub.add_parser("run")
    p_run.add_argument("--name", required=True)
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    if args.cmd == "pair":
        body = do_pair(args.core, args.code, args.name, CONFIG_DIR, force=args.force)
        print(f"Celular SIMULADO pareado como «{body['device_id']}».")
        return
    path = CONFIG_DIR / f"sim_{slug(args.name)}.json"
    if not path.is_file():
        raise SystemExit(f"«{args.name}» ainda não foi pareado. Rode: python -m jarvis_phone_sim pair --code ... --name \"{args.name}\"")
    creds = json.loads(path.read_text(encoding="utf-8"))
    phone = PhoneSimulator(creds["device_id"], creds["token"])
    print(f"Simulando «{args.name}» (nada é executado num celular de verdade). Ctrl+C para sair.")
    try:
        asyncio.run(serve_forever(phone, creds["core_url"], creds["token"]))
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
