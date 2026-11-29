"""Configuração e armazenamento local da Sexta-feira.

Tudo fica em %APPDATA%/SextaFeira (ou ~/.sexta-feira em Linux/Mac).
Nada é enviado para a internet.
"""
from __future__ import annotations

import json
import os
import threading
from pathlib import Path
from typing import Any

if os.name == "nt":
    DATA_DIR = Path(os.environ.get("APPDATA", Path.home())) / "SextaFeira"
else:
    DATA_DIR = Path.home() / ".sexta-feira"
DATA_DIR.mkdir(parents=True, exist_ok=True)

DEFAULTS: dict[str, Any] = {
    "nome_usuario": "",
    "tratamento": "senhor",  # como ela te chama: senhor, senhora, chefe, pelo nome...
    "nome_assistente": "Sexta-feira",
    "palavra_ativacao": ["sexta-feira", "sexta feira", "ei sexta"],
    "personalidade": "mordomo",  # mordomo, divertida, profissional, sarcastica, zen
    "cerebro": "ollama",  # ollama, groq, gemini, openai, anthropic, simples
    "modelo_ollama": "qwen3:4b-instruct",
    "chaves_api": {},  # {"groq": "...", "gemini": "...", ...}
    "voz": "edge:en-US-EmmaMultilingualNeural",  # edge:<voz> (online) ou piper:<modelo> (offline)
    "estilo_voz": "sexta",
    "velocidade_voz": "+0%",
    "player_musica": "youtube",
    "voz_ativa": True,
    "sempre_ouvindo": True,
    "atalho_falar": "ctrl+alt+space",
    "microfone": "",  # vazio = escolhe sozinha (ignora microfones virtuais)
    "modo_so_executar": False,
    "cidade": "",
    "chave_pix": "",
    "whisper_modelo": "small",
    "whisper_dispositivo": "auto",
    "permissoes": {
        "desligar_pc": "perguntar",
        "organizar_arquivos": "perguntar",
        "fechar_programas": "perguntar",
        "claude_code": "perguntar",
    },
}


class Store:
    """Arquivo JSON thread-safe."""

    def __init__(self, name: str, default: Any):
        self.path = DATA_DIR / f"{name}.json"
        self._lock = threading.RLock()
        self._default = default
        self.data = self._load()

    def _load(self) -> Any:
        if self.path.exists():
            try:
                return json.loads(self.path.read_text(encoding="utf-8"))
            except (json.JSONDecodeError, OSError):
                pass
        return json.loads(json.dumps(self._default))

    def save(self) -> None:
        with self._lock:
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps(self.data, ensure_ascii=False, indent=2), encoding="utf-8")
            tmp.replace(self.path)


class Config(Store):
    def __init__(self) -> None:
        super().__init__("config", DEFAULTS)
        for k, v in DEFAULTS.items():
            self.data.setdefault(k, v)

    def __getitem__(self, key: str) -> Any:
        return self.data.get(key, DEFAULTS.get(key))

    def __setitem__(self, key: str, value: Any) -> None:
        self.data[key] = value
        self.save()

    def get(self, key: str, default: Any = None) -> Any:
        return self.data.get(key, default)


config = Config()
