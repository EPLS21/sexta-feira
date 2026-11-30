"""Janela nativa do JARVIS Device Center (Tkinter, já incluso no Python do Windows).

Duas camadas:
  * CoreClient: fala com o Core pela API local (testada contra um Core real);
  * JarvisWindow: a interface (Tkinter). Toda chamada de rede roda em thread; a interface só é tocada na thread principal.
"""
from __future__ import annotations

import json
import math
import queue
import threading
import time
import urllib.error
import urllib.request

try:
    import tkinter as tk
except ImportError:  # Python sem Tk: desktop.py avisa o usuário
    tk = None

STATUS = {
    "pending_confirmation": "Aguardando confirmação", "queued": "Na fila", "sent": "Enviado",
    "acked": "Recebido pelo dispositivo", "running": "Executando", "done": "Concluído", "failed": "Falhou",
    "rejected": "Não executado", "cancelled": "Cancelado", "expired": "Expirado", "lost": "Resultado desconhecido",
}
STATUS_COLOR = {"done": "ok", "failed": "bad", "rejected": "bad", "lost": "bad", "cancelled": "dim",
                "expired": "dim", "pending_confirmation": "warn"}
KIND_TAG = {"windows": "PC", "android": "CEL"}

BG, PANEL, LINE = "#020a12", "#06141f", "#123246"
CYAN, GREEN, DIM, ALARM, WARN, TEXT = "#43e3ff", "#4df0b0", "#7fa0b3", "#ff4d6a", "#ffb347", "#e6f6ff"
FONT = "Segoe UI"


class ClientError(Exception):
    """Falha mostrada ao usuário (texto já em português)."""


class CoreClient:
    def __init__(self, base_url: str, token: str, timeout: float = 5.0):
        self.base, self.token, self.timeout = base_url.rstrip("/"), token, timeout

    def _call(self, method: str, path: str, body: dict | None = None) -> dict:
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(self.base + path, data=data, method=method, headers={
            "Authorization": f"Bearer {self.token}", "Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                return json.loads(resp.read() or b"{}")
        except urllib.error.HTTPError as exc:
            try:
                message = json.loads(exc.read()).get("error")
            except ValueError:
                message = None
            raise ClientError(message or f"O Core respondeu com erro {exc.code}.") from None
        except (urllib.error.URLError, OSError):
            raise ClientError("Sem conexão com o núcleo do JARVIS.") from None

    def state(self): return self._call("GET", "/api/state")

    def submit(self, text: str, target: str | None = None):
        body = {"text": text}
        if target and target != "auto":
            body["target"] = target
        return self._call("POST", "/api/commands", body)

    def decide(self, cid: str, approve: bool): return self._call("POST", f"/api/commands/{cid}/confirm", {"approve": approve})
    def cancel(self, cid: str): return self._call("POST", f"/api/commands/{cid}/cancel", {})
    def pairing(self): return self._call("POST", "/api/pairing", {})
    def emergency(self): return self._call("POST", "/api/emergency", {})
    def clear_emergency(self): return self._call("POST", "/api/emergency/clear", {})


# ----------------------------------------------------------------- texto (sem Tk, testável)
def clock_text(ts: float) -> str:
    return time.strftime("%H:%M:%S", time.localtime(ts))


def ai_text(ai: dict | None) -> tuple[str, str]:
    ai = ai or {}
    if not ai.get("enabled"):
        return "IA local desativada", DIM
    if ai.get("online") is True:
        return "IA local conectada", GREEN
    if ai.get("online") is False:
        return "IA local offline", WARN
    return "IA local: verificando", DIM


def device_status(d: dict) -> str:
    return "Online" if d.get("online") else "Offline"


def command_meta(c: dict) -> str:
    parts = [c.get("summary") if c.get("summary") not in (None, "—") else None,
             f"em {c['target_name']}" if c.get("target_name") else None,
             "interpretado pela IA" if c.get("source") == "ia" else None]
    return " · ".join(p for p in parts if p)


def device_layout(count: int, cx: float, cy: float, radius: float) -> list[tuple[float, float]]:
    out = []
    for i in range(count):
        a = -math.pi / 2 + 2 * math.pi * i / max(count, 1)
        out.append((cx + radius * math.cos(a), cy + radius * math.sin(a)))
    return out


# ------------------------------------------------------------------------------ janela
class JarvisWindow:
    POLL = 1.5

    def __init__(self, client: CoreClient, pair_this_pc=None, root=None, voice_factory=None):
        if tk is None:
            raise RuntimeError("Tkinter não está disponível neste Python.")
        self.client, self.pair_this_pc = client, pair_this_pc
        self.voice_factory, self.listener = voice_factory, None
        self.inbox: queue.Queue = queue.Queue()
        self.state: dict = {"devices": [], "commands": [], "panic": False, "ai": {}}
        self.connected = False
        self._last_render = None
        self._angle = 0.0
        self._closing = False
        self.root = root or tk.Tk()
        self.root.title("JARVIS Device Center")
        self.root.geometry("1120x740")
        self.root.minsize(900, 620)
        self.root.configure(bg=BG)
        self.target = tk.StringVar(value="auto")
        self._build()
        self.root.protocol("WM_DELETE_WINDOW", self.close)
        threading.Thread(target=self._poll_loop, daemon=True).start()
        self.root.after(200, self._drain)
        self.root.after(40, self._animate)

    # ---- construção
    def _build(self):
        r = self.root
        r.columnconfigure(0, weight=3)
        r.columnconfigure(1, weight=2)
        r.rowconfigure(1, weight=1)
        top = tk.Frame(r, bg=BG)
        top.grid(row=0, column=0, columnspan=2, sticky="ew", padx=20, pady=(14, 8))
        tk.Label(top, text="J A R V I S   D E V I C E   C E N T E R", bg=BG, fg=CYAN,
                 font=(FONT, 15, "bold")).pack(side="left")
        self.panic_btn = tk.Button(top, text="Parar tudo", command=self.toggle_emergency, bg=BG, fg=ALARM,
                                   activebackground=ALARM, activeforeground=BG, relief="solid", bd=1,
                                   font=(FONT, 10, "bold"), padx=14, pady=4, cursor="hand2")
        self.panic_btn.pack(side="right")
        self.ai_pill = tk.Label(top, bg=BG, font=(FONT, 9), padx=10)
        self.ai_pill.pack(side="right")
        self.core_pill = tk.Label(top, bg=BG, font=(FONT, 9), padx=10)
        self.core_pill.pack(side="right")

        left = tk.Frame(r, bg=BG)
        left.grid(row=1, column=0, sticky="nsew", padx=(20, 10))
        left.rowconfigure(1, weight=1)
        left.columnconfigure(0, weight=1)
        head = tk.Frame(left, bg=BG)
        head.grid(row=0, column=0, sticky="ew")
        tk.Label(head, text="Dispositivos", bg=BG, fg=TEXT, font=(FONT, 13)).pack(side="left")
        tk.Button(head, text="Parear dispositivo", command=self.open_pairing, bg=BG, fg=CYAN, relief="solid", bd=1,
                  activebackground=PANEL, activeforeground=CYAN, font=(FONT, 9), padx=10,
                  cursor="hand2").pack(side="right")
        self.canvas = tk.Canvas(left, bg=BG, highlightthickness=0, width=560, height=440)
        self.canvas.grid(row=1, column=0, sticky="nsew")
        self.arcs = []
        self.canvas.bind("<Configure>", lambda e: self._draw_devices())

        right = tk.Frame(r, bg=BG)
        right.grid(row=1, column=1, sticky="nsew", padx=(10, 20))
        right.rowconfigure(1, weight=1)
        right.columnconfigure(0, weight=1)
        tk.Label(right, text="Histórico de comandos", bg=BG, fg=TEXT, font=(FONT, 13)).grid(row=0, column=0, sticky="w")
        self.hist = tk.Text(right, bg=PANEL, fg=TEXT, bd=0, wrap="word", state="disabled", font=(FONT, 10),
                            padx=10, pady=8, cursor="arrow", highlightthickness=1, highlightbackground=LINE)
        sb = tk.Scrollbar(right, command=self.hist.yview)
        self.hist.configure(yscrollcommand=sb.set)
        self.hist.grid(row=1, column=0, sticky="nsew", pady=(6, 0))
        sb.grid(row=1, column=1, sticky="ns", pady=(6, 0))
        self.hist.tag_configure("cmd", foreground=TEXT, font=(FONT, 11, "bold"), spacing1=10)
        self.hist.tag_configure("meta", foreground=DIM, font=(FONT, 9))
        self.hist.tag_configure("detail", foreground=TEXT, font=(FONT, 10))
        for tag, color in (("ok", GREEN), ("bad", ALARM), ("dim", DIM), ("warn", WARN), ("info", CYAN)):
            self.hist.tag_configure(tag, foreground=color, font=(FONT, 10, "bold"))

        dock = tk.Frame(r, bg=PANEL, highlightthickness=1, highlightbackground=CYAN)
        dock.grid(row=2, column=0, columnspan=2, sticky="ew")
        dock.columnconfigure(0, weight=1)
        tk.Label(dock, text="Comando central", bg=PANEL, fg=CYAN, font=(FONT, 13)).grid(row=0, column=0, sticky="w",
                                                                                          padx=20, pady=(12, 0))
        tk.Label(dock, text="Enviar uma solicitação para qualquer dispositivo autorizado.", bg=PANEL, fg=DIM,
                 font=(FONT, 9)).grid(row=1, column=0, sticky="w", padx=20)
        self.targets = tk.Frame(dock, bg=PANEL)
        self.targets.grid(row=2, column=0, sticky="w", padx=20, pady=6)
        row = tk.Frame(dock, bg=PANEL)
        row.grid(row=3, column=0, sticky="ew", padx=20, pady=(0, 4))
        row.columnconfigure(0, weight=1)
        self.entry = tk.Entry(row, bg=BG, fg=TEXT, insertbackground=CYAN, relief="solid", bd=1, font=(FONT, 12))
        self.entry.grid(row=0, column=0, sticky="ew", ipady=7)
        self.entry.bind("<Return>", lambda e: self.send())
        self.send_btn = tk.Button(row, text="Enviar", command=self.send, bg=BG, fg=CYAN, relief="solid", bd=1,
                                  activebackground=CYAN, activeforeground=BG, font=(FONT, 11, "bold"), padx=22,
                                  cursor="hand2")
        self.send_btn.grid(row=0, column=1, padx=(10, 0), sticky="ns")
        self.mic_btn = tk.Button(row, text="Microfone desligado", command=self.toggle_mic, bg=BG, fg=DIM,
                                 relief="solid", bd=1, activebackground=PANEL, activeforeground=CYAN,
                                 font=(FONT, 10), padx=12, cursor="hand2")
        self.mic_btn.grid(row=0, column=2, padx=(10, 0), sticky="ns")
        if self.voice_factory is None:
            self.mic_btn.grid_remove()
        self.feedback = tk.Label(dock, text="Exemplo: “JARVIS, abra meu projeto no computador.”", bg=PANEL, fg=DIM,
                                 font=(FONT, 9), anchor="w")
        self.feedback.grid(row=4, column=0, sticky="ew", padx=20, pady=(0, 12))
        self._rebuild_targets([])
        self.entry.focus_set()

    # ---- rede em segundo plano
    def _bg(self, fn, done=None):
        def run():
            try:
                res, err = fn(), None
            except ClientError as exc:
                res, err = None, str(exc)
            except Exception as exc:  # noqa: BLE001
                res, err = None, f"Erro inesperado: {exc}"
            self.inbox.put((done, res, err))
        threading.Thread(target=run, daemon=True).start()

    def _poll_loop(self):
        while not self._closing:
            try:
                self.inbox.put((self._on_state, self.client.state(), None))
            except ClientError:
                self.inbox.put((self._on_state, None, "offline"))
            time.sleep(self.POLL)

    def _drain(self):
        try:
            while True:
                done, res, err = self.inbox.get_nowait()
                if done:
                    done(res, err)
        except queue.Empty:
            pass
        if not self._closing:
            self.root.after(200, self._drain)

    # ---- estado → tela
    def _on_state(self, state, err):
        self.connected = err is None
        if state:
            self.state = state
        self.refresh()

    def refresh(self):
        s = self.state
        self.core_pill.configure(text="Núcleo conectado" if self.connected else "Sem conexão com o núcleo",
                                 fg=GREEN if self.connected else ALARM)
        text, color = ai_text(s.get("ai"))
        self.ai_pill.configure(text=text, fg=color)
        panic = bool(s.get("panic"))
        self.panic_btn.configure(text="Liberar comandos" if panic else "Parar tudo")
        signature = json.dumps([s.get("devices"), s.get("commands"), panic], sort_keys=True, default=str)
        if signature == self._last_render:
            return
        self._last_render = signature
        self._rebuild_targets(s.get("devices", []))
        self._draw_devices()
        self._render_history()

    def _rebuild_targets(self, devices):
        for w in self.targets.winfo_children():
            w.destroy()
        valid = {"auto"} | {d["id"] for d in devices}
        if self.target.get() not in valid:
            self.target.set("auto")
        for value, label in [("auto", "Automático")] + [(d["id"], d["name"]) for d in devices]:
            tk.Radiobutton(self.targets, text=label, value=value, variable=self.target, indicatoron=0, bg=BG, fg=DIM,
                           selectcolor=PANEL, activebackground=PANEL, activeforeground=CYAN, relief="solid", bd=1,
                           font=(FONT, 9), padx=12, pady=3, cursor="hand2").pack(side="left", padx=(0, 6))

    def _draw_devices(self):
        c = self.canvas
        c.delete("node")
        w, h = max(c.winfo_width(), 560), max(c.winfo_height(), 440)
        cx, cy = w / 2, h / 2 - 5
        self._center = (cx, cy)
        if not self.arcs:
            self.arcs = [c.create_arc(0, 0, 1, 1, style="arc", outline=color, width=wd, start=0, extent=ext)
                         for color, wd, ext in ((CYAN, 3, 110), ("#1f6fb5", 2, 140), ("#1a4f73", 1, 90))]
            self.core_text = c.create_text(cx, cy, text="Núcleo", fill=CYAN, font=(FONT, 11))
        for arc, r in zip(self.arcs, (62, 88, 114)):
            c.coords(arc, cx - r, cy - r, cx + r, cy + r)
        c.coords(self.core_text, cx, cy)
        devices = self.state.get("devices", [])
        if not devices:
            c.create_text(cx, cy + 150, text="Nenhum dispositivo pareado.\nClique em Parear dispositivo.", fill=DIM,
                          font=(FONT, 10), justify="center", tags="node")
        for d, (x, y) in zip(devices, device_layout(len(devices), cx, cy, min(w, h) / 2 - 62)):
            online = bool(d.get("online"))
            color = GREEN if online else "#4a6372"
            c.create_line(cx, cy, x, y, fill=color, dash=(4, 4), tags="node")
            c.create_oval(x - 28, y - 28, x + 28, y + 28, fill=BG, outline=color, width=2, tags="node")
            c.create_text(x, y, text=KIND_TAG.get(d.get("kind"), "?"), fill=color, font=(FONT, 11, "bold"), tags="node")
            c.create_text(x, y + 42, text=d["name"], fill=TEXT, font=(FONT, 10), tags="node")
            queued = f" · {d['queued']} na fila" if d.get("queued") else ""
            c.create_text(x, y + 58, text=device_status(d) + queued, fill=color if online else DIM,
                          font=(FONT, 9), tags="node")

    def _animate(self):
        if self._closing:
            return
        self._angle = (self._angle + 3) % 360
        for i, arc in enumerate(self.arcs):
            self.canvas.itemconfigure(arc, start=(self._angle * (1 + i * 0.6) * (-1 if i % 2 else 1)) % 360)
        self.root.after(40, self._animate)

    def _render_history(self):
        h = self.hist
        h.configure(state="normal")
        h.delete("1.0", "end")
        commands = self.state.get("commands", [])
        if not commands:
            h.insert("end", "\nNenhum comando ainda. Escreva um pedido no Comando central.", "meta")
        devices = {d["id"]: d for d in self.state.get("devices", [])}
        for c in commands:
            h.insert("end", f"“{c['text']}”   ", "cmd")
            h.insert("end", clock_text(c["created_at"]) + "\n", "meta")
            meta = command_meta(c)
            if meta:
                h.insert("end", meta + "\n", "meta")
            status = c.get("status", "")
            h.insert("end", STATUS.get(status, status) + "\n", STATUS_COLOR.get(status, "info"))
            if status == "pending_confirmation":
                h.insert("end", "Ação sensível: ela só é enviada depois da sua confirmação.\n", "detail")
            detail = (c.get("result") or {}).get("detail")
            if detail:
                h.insert("end", detail + "\n", "detail")
            buttons = []
            if status == "pending_confirmation":
                buttons += [("Confirmar", lambda c=c: self.decide(c, True)), ("Recusar", lambda c=c: self.decide(c, False))]
            elif status == "queued":
                buttons.append(("Cancelar", lambda c=c: self.cancel(c)))
            for dev_id in (c.get("result") or {}).get("candidates") or []:
                if dev_id in devices:
                    buttons.append((f"Enviar para {devices[dev_id]['name']}",
                                    lambda c=c, i=dev_id: self.resend(c, i)))
            for label, fn in buttons:
                b = tk.Button(h, text=label, command=fn, bg=PANEL, fg=WARN if label == "Confirmar" else CYAN,
                              relief="solid", bd=1, font=(FONT, 9), padx=8, cursor="hand2")
                h.window_create("end", window=b, padx=2, pady=3)
            if buttons:
                h.insert("end", "\n")
        h.configure(state="disabled")

    # ---- ações do usuário
    def say(self, text, color=DIM):
        self.feedback.configure(text=text, fg=color)

    def send(self):
        text = self.entry.get().strip()
        if not text:
            self.say("Escreva o que o JARVIS deve fazer.", ALARM)
            return
        self.send_btn.configure(state="disabled")
        self._bg(lambda: self.client.submit(text, self.target.get()), lambda cmd, err: self._sent(cmd, err))

    def _sent(self, cmd, err):
        self.send_btn.configure(state="normal")
        if err:
            self.say(err, ALARM)
        elif cmd["status"] == "rejected":
            self.say(cmd["result"]["detail"], ALARM)
        else:
            self.entry.delete(0, "end")
            where = f" em {cmd['target_name']}" if cmd.get("target_name") else ""
            self.say(f"{STATUS.get(cmd['status'], cmd['status'])}: {cmd['summary']}{where}.",
                     WARN if cmd["status"] == "pending_confirmation" else GREEN)
        self._poll_now()

    def _poll_now(self):
        self._bg(self.client.state, lambda s, e: self._on_state(s, e))

    def _after_op(self, res, err):
        if err:
            self.say(err, ALARM)
        self._poll_now()

    def decide(self, c, approve): self._bg(lambda: self.client.decide(c["id"], approve), self._after_op)
    def cancel(self, c): self._bg(lambda: self.client.cancel(c["id"]), self._after_op)
    def resend(self, c, dev_id): self._bg(lambda: self.client.submit(c["text"], dev_id), lambda r, e: self._sent(r, e))

    def toggle_emergency(self):
        fn = self.client.clear_emergency if self.state.get("panic") else self.client.emergency
        self._bg(fn, self._after_op)

    def open_pairing(self):
        win = tk.Toplevel(self.root)
        win.title("Parear dispositivo")
        win.configure(bg=BG)
        win.geometry("460x300")
        win.transient(self.root)
        tk.Label(win, text="Código de pareamento", bg=BG, fg=TEXT, font=(FONT, 12)).pack(pady=(18, 4))
        code = tk.Label(win, text="…", bg=BG, fg=CYAN, font=("Consolas", 30, "bold"))
        code.pack()
        info = tk.Label(win, text="Gerando código…", bg=BG, fg=DIM, font=(FONT, 9), wraplength=400, justify="center")
        info.pack(pady=8)
        pc_btn = tk.Button(win, text="Parear este PC agora", bg=BG, fg=GREEN, relief="solid", bd=1, font=(FONT, 10, "bold"),
                           padx=14, pady=4, cursor="hand2", state="disabled")
        pc_btn.pack(pady=6)
        if self.pair_this_pc is None:
            pc_btn.pack_forget()

        def got(res, err):
            if err:
                code.configure(text="—")
                info.configure(text=err, fg=ALARM)
                return
            code.configure(text=res["code"])
            info.configure(text="Vale por 5 minutos e só pode ser usado uma vez. Para um celular, digite este código "
                                "no aplicativo JARVIS do aparelho.", fg=DIM)
            pc_btn.configure(state="normal", command=lambda: pair_pc(res["code"]))

        def pair_pc(value):
            pc_btn.configure(state="disabled")
            info.configure(text="Pareando este PC…", fg=DIM)
            self._bg(lambda: self.pair_this_pc(value), done_pc)

        def done_pc(res, err):
            if err:
                info.configure(text=err, fg=ALARM)
            else:
                info.configure(text="Este PC foi pareado e já está conectado.", fg=GREEN)
                self._poll_now()

        self._bg(self.client.pairing, got)

    # ---- voz
    def toggle_mic(self):
        if self.listener is not None:
            self.listener.stop(timeout=0.5)
            self.listener = None
            self._mic_off()
            self.say("Microfone desligado.")
            return
        try:
            self.listener = self.voice_factory(self._voice_event)
            self.listener.start()
        except Exception as exc:  # VoiceError traz a instrução em português
            self.listener = None
            self.say(str(exc), ALARM)
            return
        self.mic_btn.configure(text="Ouvindo", fg=GREEN)
        self.say("Diga “JARVIS” e o pedido. Ex.: “JARVIS, abra o bloco de notas”.", CYAN)

    def _mic_off(self):
        self.mic_btn.configure(text="Microfone desligado", fg=DIM)

    def _voice_event(self, kind, text):  # chamado na thread do microfone
        self.inbox.put((self._on_voice, (kind, text), None))

    def _on_voice(self, event, _err):
        kind, text = event
        if kind == "partial":
            self.say(f"Ouvindo: {text}", DIM)
        elif kind == "armed":
            self.say("Pode falar, estou ouvindo.", CYAN)
        elif kind == "cancelled":
            self.say("Cancelado.", DIM)
        elif kind == "command":
            self.entry.delete(0, "end")
            self.entry.insert(0, text)
            self.send()
        elif kind == "error":
            self.listener = None
            self._mic_off()
            self.say(text, ALARM)
        elif kind == "stopped" and self.listener is not None and not self.listener.thread.is_alive():
            self.listener = None
            self._mic_off()

    def close(self):
        self._closing = True
        if self.listener is not None:
            self.listener.stop(timeout=0.5)
        self.root.destroy()

    def run(self):
        self.root.mainloop()


def run_window(base_url: str, token: str, pair_this_pc=None, voice_factory=None) -> None:
    JarvisWindow(CoreClient(base_url, token), pair_this_pc, voice_factory=voice_factory).run()
