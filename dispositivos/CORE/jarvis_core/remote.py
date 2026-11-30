"""Acesso remoto pelo Tailscale: endereço HTTPS do PC na sua rede privada e QR de pareamento.

O Core continua ouvindo só em 127.0.0.1. O `tailscale serve` (ativado SOMENTE quando você clica em
"Ativar acesso remoto") publica o Core em https://<seu-pc>.<sua-rede>.ts.net, visível apenas para os
aparelhos da SUA conta Tailscale, com certificado HTTPS válido (exigido para o app do celular e o microfone).
Os comandos executados aqui são fixos; nada vem da rede.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import urllib.request
from dataclasses import dataclass, field

WINDOWS_PATHS = (r"C:\Program Files\Tailscale\tailscale.exe", r"C:\Program Files (x86)\Tailscale\tailscale.exe")
INSTALL_URL = "https://tailscale.com/download/windows"


def find_tailscale() -> str | None:
    found = shutil.which("tailscale")
    if found:
        return found
    return next((p for p in WINDOWS_PATHS if os.path.isfile(p)), None)


def run_cmd(args: list[str], timeout: float = 15.0) -> tuple[int, str]:
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        proc = subprocess.run(args, capture_output=True, text=True, timeout=timeout, creationflags=flags)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return 1, str(exc)
    return proc.returncode, (proc.stdout or "") + (proc.stderr or "")


def url_answers(url: str, timeout: float = 6.0) -> bool:
    try:
        with urllib.request.urlopen(url, timeout=timeout) as resp:
            return resp.status == 200 and b'"status"' in resp.read(200)
    except OSError:
        return False


@dataclass
class RemoteStatus:
    installed: bool = False
    running: bool = False
    dns_name: str = ""
    public_url: str = ""
    serving: bool | None = None  # None = ainda não verificado
    message: str = ""
    install_url: str = INSTALL_URL
    extra: dict = field(default_factory=dict)

    def as_dict(self) -> dict:
        return {k: v for k, v in self.__dict__.items() if k != "extra"}


class Remote:
    def __init__(self, port: int, manual_url: str = "", finder=find_tailscale, runner=run_cmd, prober=url_answers):
        self.port, self.manual_url = port, manual_url.rstrip("/")
        self.finder, self.runner, self.prober = finder, runner, prober
        self._last: RemoteStatus | None = None

    def status(self) -> RemoteStatus:
        if self.manual_url:
            st = RemoteStatus(installed=True, running=True, public_url=self.manual_url, serving=None,
                              message="Endereço definido manualmente em CONFIG\\jarvis.toml.")
            self._last = st
            return st
        exe = self.finder()
        if not exe:
            st = RemoteStatus(message="Instale o Tailscale neste PC e nos celulares para conectar de fora de casa.")
        else:
            code, out = self.runner([exe, "status", "--json"])
            try:
                data = json.loads(out) if code == 0 or out.lstrip().startswith("{") else {}
            except ValueError:
                data = {}
            state = data.get("BackendState", "")
            dns = (data.get("Self") or {}).get("DNSName", "").rstrip(".")
            if state != "Running":
                st = RemoteStatus(installed=True, message="Abra o Tailscale e entre na sua conta neste PC.")
            elif not dns:
                st = RemoteStatus(installed=True, running=True,
                                  message="Ative o MagicDNS no painel do Tailscale para ter um endereço fixo.")
            else:
                st = RemoteStatus(installed=True, running=True, dns_name=dns, public_url=f"https://{dns}",
                                  serving=self._last.serving if self._last and self._last.dns_name == dns else None,
                                  message="Pronto para ativar o acesso remoto." if not (self._last and self._last.serving)
                                  else "Acesso remoto ativo.")
        self._last = st
        return st

    def enable(self) -> RemoteStatus:
        """Clique do usuário: publica o Core na rede privada e CONFERE se o endereço responde."""
        st = self.status()
        if self.manual_url or not st.public_url:
            return st
        exe = self.finder()
        code, out = self.runner([exe, "serve", "--bg", "--https=443", f"http://127.0.0.1:{self.port}"], 30.0)
        if code != 0:
            link = next((w for w in out.split() if w.startswith("https://login.tailscale.com")), "")
            st.serving = False
            st.message = ("O Tailscale pediu para ativar o HTTPS na sua conta: abra " + link + " e clique de novo."
                          if link else "O Tailscale recusou: " + " ".join(out.split())[:200])
            self._last = st
            return st
        st.serving = self.prober(st.public_url + "/health")
        st.message = ("Acesso remoto ativo e verificado: " + st.public_url) if st.serving else \
            "O Tailscale aceitou, mas o endereço ainda não respondeu. Aguarde alguns segundos e verifique de novo."
        self._last = st
        return st

    def pairing_link(self, code: str) -> str | None:
        st = self._last or self.status()
        return f"{st.public_url}/m/#pair={code}" if st.public_url else None
