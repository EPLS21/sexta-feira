"""Configuração do Core: padrões seguros, CONFIG/jarvis.toml e variáveis de ambiente."""
from __future__ import annotations

import os
import secrets
import tomllib
from dataclasses import dataclass
from pathlib import Path


@dataclass
class Settings:
    root: Path
    admin_token: str = ""
    # rede: por padrão só a própria máquina enxerga o Core. Para Tailscale, use o IP 100.x do PC.
    host: str = "127.0.0.1"
    port: int = 8765
    public_url: str = ""          # endereço HTTPS para o celular (vazio = detectar pelo Tailscale)
    tls_cert: str | None = None
    tls_key: str | None = None
    heartbeat_timeout: float = 45.0
    maintenance_interval: float = 5.0
    # comandos
    command_ttl: float = 86400.0      # fila offline: 24 h
    sensitive_ttl: float = 300.0      # comando sensível confirmado vale 5 min
    confirm_ttl: float = 300.0        # tempo para o usuário confirmar
    exec_timeout: float = 300.0       # sem resultado do dispositivo após o ack
    # pareamento
    pairing_ttl: float = 300.0
    pair_max_failures: int = 5
    pair_window: float = 300.0
    # IA (OpenJarvis)
    ai_enabled: bool = True
    ai_url: str = "http://127.0.0.1:8000"
    ai_model: str = "qwen3:8b"
    ai_key: str | None = None
    ai_timeout: float = 15.0
    db_path: Path | None = None

    @property
    def config_dir(self) -> Path:
        return self.root / "CONFIG"

    @property
    def log_dir(self) -> Path:
        return self.root / "LOGS"

    @property
    def app_dir(self) -> Path:
        """Interface Sexta-Feira (janela do PC e app do celular)."""
        return self.root / "INTERFACE" / "sexta_feira"

    @property
    def panel_dir(self) -> Path:
        return self.root / "INTERFACE" / "device_center"

    @classmethod
    def load(cls, root: Path, **overrides) -> "Settings":
        root = Path(root)
        s = cls(root=root)
        toml_path = s.config_dir / "jarvis.toml"
        if toml_path.is_file():
            with toml_path.open("rb") as fh:
                data = tomllib.load(fh)
            mapping = {
                ("server", "host"): "host", ("server", "port"): "port", ("server", "public_url"): "public_url",
                ("server", "tls_cert"): "tls_cert", ("server", "tls_key"): "tls_key",
                ("server", "heartbeat_timeout"): "heartbeat_timeout",
                ("commands", "ttl_seconds"): "command_ttl",
                ("commands", "sensitive_ttl_seconds"): "sensitive_ttl",
                ("commands", "confirm_ttl_seconds"): "confirm_ttl",
                ("ai", "enabled"): "ai_enabled", ("ai", "url"): "ai_url",
                ("ai", "model"): "ai_model", ("ai", "timeout"): "ai_timeout",
            }
            for (section, key), attr in mapping.items():
                if key in data.get(section, {}):
                    setattr(s, attr, data[section][key])
        env = os.environ
        s.host = env.get("JARVIS_HOST", s.host)
        s.port = int(env.get("JARVIS_PORT", s.port))
        s.public_url = env.get("JARVIS_PUBLIC_URL", s.public_url)
        s.ai_key = env.get("OPENJARVIS_API_KEY") or s.ai_key
        for attr, value in overrides.items():
            setattr(s, attr, value)
        if s.db_path is None:
            s.db_path = root / "MEMORY" / "jarvis.db"
        s.db_path = Path(s.db_path)
        s.db_path.parent.mkdir(parents=True, exist_ok=True)
        s.log_dir.mkdir(parents=True, exist_ok=True)
        if not s.admin_token:
            s.admin_token = env.get("JARVIS_ADMIN_TOKEN") or _load_or_create_admin_token(s.config_dir)
        return s


def _load_or_create_admin_token(config_dir: Path) -> str:
    config_dir.mkdir(parents=True, exist_ok=True)
    path = config_dir / "admin_token.txt"
    if path.is_file():
        token = path.read_text(encoding="utf-8").strip()
        if token:
            return token
    token = secrets.token_urlsafe(24)
    path.write_text(token + "\n", encoding="utf-8")
    try:
        path.chmod(0o600)
    except OSError:
        pass
    return token
