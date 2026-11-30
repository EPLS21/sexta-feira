"""Inicia o JARVIS Core:  python -m jarvis_core"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from bootstrap import setup_paths  # noqa: E402

setup_paths()

import uvicorn  # noqa: E402

from jarvis_core.app import create_app  # noqa: E402
from jarvis_core.config import Settings  # noqa: E402


def main() -> None:
    settings = Settings.load(ROOT)
    app = create_app(settings)
    scheme = "https" if settings.tls_cert and settings.tls_key else "http"
    print("=" * 64)
    print(" JARVIS Core iniciado")
    print(f" Painel: {scheme}://{settings.host}:{settings.port}/#token={settings.admin_token}")
    print(" (o token de administrador também está em CONFIG\\admin_token.txt)")
    if settings.host not in ("127.0.0.1", "localhost"):
        print(f" Atenção: ouvindo em {settings.host}. Use apenas em rede privada (Tailscale).")
    print("=" * 64, flush=True)
    uvicorn.run(app, host=settings.host, port=settings.port, log_level="info",
                ssl_certfile=settings.tls_cert, ssl_keyfile=settings.tls_key)


if __name__ == "__main__":
    main()
