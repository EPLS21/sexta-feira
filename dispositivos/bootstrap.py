"""Prepara o sys.path para os pacotes do JARVIS (cada pasta do projeto é um pacote)."""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
PACKAGE_DIRS = ("CORE", "WINDOWS", "SECURITY", "NETWORK", "AI", "ANDROID/simulador")


def setup_paths() -> Path:
    for name in PACKAGE_DIRS:
        path = str(ROOT / name)
        if path not in sys.path:
            sys.path.insert(0, path)
    return ROOT
