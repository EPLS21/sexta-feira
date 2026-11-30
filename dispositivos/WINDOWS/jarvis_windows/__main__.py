"""CLI do agente do PC.

  python -m jarvis_windows pair --core http://127.0.0.1:8765 --code XXXX-XXXX --name PC
  python -m jarvis_windows run
  python -m jarvis_windows check
"""
from __future__ import annotations

import argparse
import asyncio
import json
import logging
import sys
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from bootstrap import setup_paths  # noqa: E402

setup_paths()

from jarvis_windows.agent import AgentConfig, DeviceAgent  # noqa: E402

CONFIG_DIR = ROOT / "CONFIG"
CREDENTIALS = CONFIG_DIR / "pc_device.json"
AGENT_TOML = CONFIG_DIR / "pc_agent.toml"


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
    """Troca o código de pareamento por um token e o grava em CONFIG/pc_device.json."""
    target = Path(config_dir) / "pc_device.json"
    if target.exists() and not force:
        raise SystemExit(f"Já existe {target}. Use --force para parear de novo (o token antigo será perdido).")
    caps = DeviceAgent("x", "x", AgentConfig()).capabilities
    status, body = post(core_url.rstrip("/") + "/api/pair",
                        {"code": code, "name": name, "kind": "windows", "capabilities": caps,
                         "aliases": ["computador", "pc"]})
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


def load_agent() -> tuple[DeviceAgent, dict]:
    if not CREDENTIALS.is_file():
        raise SystemExit("Este PC ainda não foi pareado. Rode: python -m jarvis_windows pair --code XXXX-XXXX")
    creds = json.loads(CREDENTIALS.read_text(encoding="utf-8"))
    return DeviceAgent(creds["device_id"], creds["token"], AgentConfig.load(AGENT_TOML)), creds


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="jarvis_windows")
    sub = parser.add_subparsers(dest="cmd", required=True)
    p_pair = sub.add_parser("pair", help="parear este PC com o Core")
    p_pair.add_argument("--core", default="http://127.0.0.1:8765")
    p_pair.add_argument("--code", required=True)
    p_pair.add_argument("--name", default="PC")
    p_pair.add_argument("--force", action="store_true")
    sub.add_parser("run", help="conectar ao Core e executar comandos")
    sub.add_parser("check", help="diagnóstico da configuração local")
    args = parser.parse_args(argv)

    (ROOT / "LOGS").mkdir(exist_ok=True)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s",
                        handlers=[logging.FileHandler(ROOT / "LOGS" / "pc_agent.log", encoding="utf-8"),
                                  logging.StreamHandler()])
    if args.cmd == "pair":
        body = do_pair(args.core, args.code, args.name, CONFIG_DIR, force=args.force)
        print(f"PC pareado como «{body['device_id']}». Credenciais salvas em {CREDENTIALS}")
    elif args.cmd == "check":
        cfg = AgentConfig.load(AGENT_TOML)
        print(f"Pareado: {'sim' if CREDENTIALS.is_file() else 'NÃO'}")
        print(f"pc_agent.toml: {'encontrado' if AGENT_TOML.is_file() else 'ausente (usando padrões)'}")
        print(f"Projetos: {', '.join(cfg.projects) or '(nenhum configurado)'}")
        print(f"Aplicativos permitidos: {', '.join(sorted(cfg.apps))}")
        print(f"Pastas de pesquisa: {', '.join(cfg.search_roots)}")
        try:
            import websockets  # noqa: F401
            print("Pacote websockets: ok")
        except ImportError:
            print("Pacote websockets: AUSENTE (rode install.bat ou pip install -r requirements.txt)")
    else:
        agent, creds = load_agent()
        try:
            asyncio.run(agent.run(creds["core_url"], creds["token"]))
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
