"""Operações reais no sistema operacional (Windows). Nenhuma usa shell nem texto livre de rede.

IMPORTANTE: este módulo só foi exercitado em Linux nos testes automáticos (onde as operações
exclusivas do Windows falham com BackendError). As chamadas Win32 precisam ser validadas no seu PC
com `python -m jarvis_windows check` e testes manuais.
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
import threading
import time


class BackendError(RuntimeError):
    """A operação não pôde ser feita (e o motivo é mostrado ao usuário)."""


def _need_windows() -> None:
    if sys.platform != "win32":
        raise BackendError("Esta ação só está disponível no Windows.")


_SPEAK_SCRIPT = (
    "Add-Type -AssemblyName System.Speech;"
    "$s = New-Object System.Speech.Synthesis.SpeechSynthesizer;"
    "if ($env:JARVIS_VOICE) { $s.SelectVoice($env:JARVIS_VOICE) } else {"
    "try { $s.SelectVoiceByHints([System.Speech.Synthesis.VoiceGender]::Male,"
    "[System.Speech.Synthesis.VoiceAge]::Adult,0,[System.Globalization.CultureInfo]::GetCultureInfo('pt-BR')) } catch {} };"
    "$s.Rate = [int]$env:JARVIS_RATE;"
    "$s.Speak($env:JARVIS_TEXT)"
)


_MACS_SCRIPT = ("Get-NetAdapter -Physical | Where-Object Status -eq 'Up' | "
                "Sort-Object -Property @{Expression={$_.MediaType -ne '802.3'}} | "
                "ForEach-Object { $_.MacAddress }")


_START_APPS_SCRIPT = ("[Console]::OutputEncoding = [Text.Encoding]::UTF8;"
                      "Get-StartApps | Select-Object Name, AppID | ConvertTo-Json -Compress")
_APPID = re.compile(r"^[^\x00-\x1f\"<>|]{1,512}$")


class WindowsBackend:
    # --- aplicativos instalados (menu Iniciar): abre qualquer app instalado, só pelo nome
    def installed_apps(self) -> list[tuple[str, str]]:
        """(nome, AppID) de tudo que aparece no menu Iniciar (programas e apps da Microsoft Store)."""
        _need_windows()
        out = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", _START_APPS_SCRIPT],
                             capture_output=True, text=True, encoding="utf-8", timeout=30,
                             creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        import json
        try:
            data = json.loads(out.stdout or "[]")
        except ValueError:
            raise BackendError("Não consegui listar os aplicativos instalados.") from None
        if isinstance(data, dict):
            data = [data]
        return [(str(d.get("Name", "")), str(d.get("AppID", ""))) for d in data if d.get("Name") and d.get("AppID")]

    def launch_installed(self, app_id: str) -> str:
        """Abre um app do menu Iniciar pelo AppID (o mesmo que clicar nele). Sem argumentos extras."""
        _need_windows()
        if not _APPID.match(app_id):
            raise BackendError("Aplicativo inválido.")
        subprocess.Popen(["explorer.exe", "shell:AppsFolder\\" + app_id], shell=False, close_fds=True,
                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return "aberto pelo menu Iniciar"

    # --- rede (para ligar o PC à distância)
    def wake_macs(self) -> list[str]:
        """MACs das placas de rede físicas conectadas (cabo primeiro). Só leitura."""
        _need_windows()
        out = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", _MACS_SCRIPT],
                             capture_output=True, text=True, timeout=15,
                             creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        return [line.strip() for line in out.stdout.splitlines() if line.strip()][:4]

    # --- abrir coisas
    def open_path(self, path: str) -> str:
        _need_windows()
        os.startfile(path)  # noqa: S606 - o caminho já foi validado pelo agente
        return "aberto"

    def launch(self, argv: list[str]) -> str:
        exe = shutil.which(argv[0])
        if exe is None:
            raise BackendError(f"Executável «{argv[0]}» não encontrado no PC.")
        proc = subprocess.Popen([exe, *argv[1:]], shell=False, close_fds=True,
                                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        time.sleep(0.8)
        code = proc.poll()
        if os.path.basename(exe).lower() == "explorer.exe" and code in (0, 1):
            # o explorer.exe repassa o pedido ao Explorador que já está aberto e sai com código 1: é o normal
            return "pedido enviado ao Explorador de Arquivos"
        if code not in (None, 0):
            raise BackendError(f"O programa terminou com erro (código {code}).")
        return f"processo {proc.pid} iniciado"

    # --- janelas
    def _user32(self):
        _need_windows()
        import ctypes
        return ctypes.windll.user32

    def window(self, op: str) -> str:
        u = self._user32()
        if op in ("minimize_all", "restore_all"):
            method = "MinimizeAll" if op == "minimize_all" else "UndoMinimizeALL"
            r = subprocess.run(["powershell", "-NoProfile", "-Command",
                                f"(New-Object -ComObject Shell.Application).{method}()"],
                               capture_output=True, timeout=15)
            if r.returncode != 0:
                raise BackendError("O Windows recusou o comando de janelas.")
            return "todas as janelas minimizadas" if op == "minimize_all" else "janelas restauradas"
        if op == "switch_next":
            VK_MENU, VK_TAB, UP = 0x12, 0x09, 0x0002
            u.keybd_event(VK_MENU, 0, 0, 0)
            u.keybd_event(VK_TAB, 0, 0, 0)
            u.keybd_event(VK_TAB, 0, UP, 0)
            u.keybd_event(VK_MENU, 0, UP, 0)
            return "Alt+Tab enviado (a janela em primeiro plano pode demorar a mudar)"
        hwnd = u.GetForegroundWindow()
        if not hwnd:
            raise BackendError("Nenhuma janela ativa.")
        if op == "maximize_active":
            u.ShowWindow(hwnd, 3)
            if not u.IsZoomed(hwnd):
                raise BackendError("A janela ativa não pôde ser maximizada.")
            return "janela ativa maximizada"
        if op == "minimize_active":
            u.ShowWindow(hwnd, 6)
            if not u.IsIconic(hwnd):
                raise BackendError("A janela ativa não pôde ser minimizada.")
            return "janela ativa minimizada"
        raise BackendError("Operação de janela desconhecida.")

    def close_active_window(self) -> str:
        import ctypes
        u = self._user32()
        hwnd = u.GetForegroundWindow()
        if not hwnd:
            raise BackendError("Nenhuma janela ativa.")
        buf = ctypes.create_unicode_buffer(256)
        u.GetWindowTextW(hwnd, buf, 256)
        if not u.PostMessageW(hwnd, 0x0010, 0, 0):  # WM_CLOSE: o programa ainda pode pedir para salvar
            raise BackendError("O Windows recusou o pedido de fechamento.")
        return f"pedido de fechamento enviado à janela «{buf.value or 'sem título'}»"

    def _top_windows(self) -> list[tuple[int, str, str]]:
        """Janelas de programas visíveis: (hwnd, título, executável em minúsculas). Sem a área de trabalho,
        a barra de tarefas, janelas de ferramenta e as janelas da própria Sexta-Feira."""
        import ctypes
        from ctypes import wintypes
        u = self._user32()
        k = ctypes.windll.kernel32
        k.OpenProcess.restype = wintypes.HANDLE
        own = os.getpid()
        skip_classes = {"Progman", "WorkerW", "Shell_TrayWnd", "Shell_SecondaryTrayWnd", "Windows.UI.Core.CoreWindow"}
        found: list[tuple[int, str, str]] = []

        @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
        def visit(hwnd, _):
            if not u.IsWindowVisible(hwnd) or u.GetWindow(hwnd, 4):  # GW_OWNER: janelas filhas de diálogo
                return True
            if u.GetWindowLongW(hwnd, -20) & 0x80:  # WS_EX_TOOLWINDOW
                return True
            title = ctypes.create_unicode_buffer(256)
            u.GetWindowTextW(hwnd, title, 256)
            cls = ctypes.create_unicode_buffer(128)
            u.GetClassNameW(hwnd, cls, 128)
            if not title.value or cls.value in skip_classes:
                return True
            pid = wintypes.DWORD()
            u.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            if pid.value == own:
                return True
            exe = ""
            h = k.OpenProcess(0x1000, False, pid.value)  # PROCESS_QUERY_LIMITED_INFORMATION
            if h:
                buf = ctypes.create_unicode_buffer(520)
                size = wintypes.DWORD(520)
                if k.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(size)):
                    exe = os.path.basename(buf.value).lower()
                k.CloseHandle(h)
            found.append((hwnd, title.value, exe))
            return True

        u.EnumWindows(visit, 0)
        return found

    def close_windows(self, exe_names: list[str] | None) -> list[str]:
        """Pede para fechar (WM_CLOSE) as janelas desses executáveis, ou de todos os programas (None).
        Devolve os títulos das janelas que receberam o pedido."""
        u = self._user32()
        wanted = {n.lower() for n in exe_names} if exe_names else None
        closed = []
        for hwnd, title, exe in self._top_windows():
            if wanted is not None and exe not in wanted:
                continue
            if u.PostMessageW(hwnd, 0x0010, 0, 0):
                closed.append(title)
        return closed

    # --- sistema
    def lock(self) -> str:
        if not self._user32().LockWorkStation():
            raise BackendError("O Windows não bloqueou a tela.")
        return "tela bloqueada"

    def shutdown(self, delay: int) -> str:
        _need_windows()
        r = subprocess.run(["shutdown", "/s", "/t", str(int(delay)), "/c", "JARVIS: desligamento solicitado"],
                           capture_output=True, timeout=15)
        if r.returncode != 0:
            raise BackendError("O Windows recusou o desligamento.")
        return f"desligamento agendado em {delay} s (para cancelar: shutdown /a)"

    # --- voz e avisos
    def notify(self, title: str, text: str) -> str:
        _need_windows()
        import ctypes
        threading.Thread(target=ctypes.windll.user32.MessageBoxW, args=(0, text, title, 0x40), daemon=True).start()
        return "aviso aberto na tela do PC (sem confirmação de leitura)"

    def speak(self, text: str, voice: str = "", rate: int = 0) -> str:
        """Mesma voz e velocidade escolhidas nos Ajustes (valem para o PC e o celular)."""
        _need_windows()
        env = {**os.environ, "JARVIS_TEXT": text, "JARVIS_VOICE": voice[:80], "JARVIS_RATE": str(max(-10, min(10, rate)))}
        exes = ["powershell"]
        ps32 = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "SysWOW64", "WindowsPowerShell", "v1.0",
                            "powershell.exe")
        if voice and os.path.isfile(ps32):
            exes.insert(0, ps32)   # vozes de terceiros (ex.: IVONA) costumam existir só em 32 bits
        for exe in exes:
            r = subprocess.run([exe, "-NoProfile", "-Command", _SPEAK_SCRIPT],
                               env=env, capture_output=True, timeout=60,
                               creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            if r.returncode == 0:
                break
        if r.returncode != 0:
            raise BackendError("A síntese de voz do Windows falhou.")
        return "fala concluída"
