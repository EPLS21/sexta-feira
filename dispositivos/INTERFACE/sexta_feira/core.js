// Sexta-Feira: conexão com o Core, compartilhada pela janela do PC e pelo app do celular.
// PC      -> /app/#token=<admin>  : API de administrador + WebSocket do painel
// Celular -> /m/#pair=<código>    : pareia como dispositivo, WebSocket de dispositivo (controller)

export const STATUS = {
  pending_confirmation: "Aguardando confirmação", queued: "Na fila", sent: "Enviado",
  acked: "Recebido", running: "Executando", done: "Concluído", failed: "Falhou",
  rejected: "Não executado", cancelled: "Cancelado", expired: "Expirado", lost: "Resultado desconhecido",
};
export const STATUS_TONE = {
  done: "ok", failed: "bad", rejected: "bad", lost: "bad", cancelled: "dim", expired: "dim",
  pending_confirmation: "warn",
};

const PHONE_CAPS = ["notify", "speak"];

// ------------------------------------------------------------------ app Android (ponte nativa)
// Dentro do app Sexta-Feira para Android existe window.SextaNative (voz, fala e notificações do sistema).
// Os avisos do app chegam em window.sextaNative(evento).
export const nativeApp = () => (typeof window !== "undefined" && window.SextaNative) || null;
const nativeHandlers = new Set();
if (typeof window !== "undefined") window.sextaNative = (ev) => nativeHandlers.forEach((fn) => fn(ev));
export function onNative(fn) { nativeHandlers.add(fn); return () => nativeHandlers.delete(fn); }
const CRED_KEY = "sexta.device";
const PING_MS = 15000;

function store(key, value) {
  try {
    if (value === undefined) return JSON.parse(localStorage.getItem(key) || "null");
    if (value === null) localStorage.removeItem(key); else localStorage.setItem(key, JSON.stringify(value));
  } catch { /* modo privado: sem memória local */ }
  return null;
}

export class Emitter {
  constructor() { this.handlers = {}; }
  on(ev, fn) { (this.handlers[ev] ||= []).push(fn); return this; }
  emit(ev, data) { (this.handlers[ev] || []).forEach((fn) => fn(data)); }
}

export function readHash() {
  const out = {};
  for (const part of location.hash.replace(/^#/, "").split("&")) {
    const [k, v] = part.split("=");
    if (k) out[decodeURIComponent(k)] = decodeURIComponent(v || "");
  }
  return out;
}

export function clearHash() {
  try { history.replaceState(null, "", location.pathname + location.search); } catch { /* ignore */ }
}

export function guessPhoneName(ua = navigator.userAgent, model = "") {
  const text = `${model} ${ua}`;
  if (/SM-G78\d/i.test(text)) return "S20 FE";
  if (/POCO|2505\w*PC|24\d{2}\w*PC/i.test(text)) return "POCO F7";
  if (model && model !== "K") return model;
  if (/Android/i.test(ua)) return "Celular";
  return "Aparelho";
}

// O Chrome/Brave escondem o modelo no texto do navegador; este pedido devolve o modelo real (ex.: SM-G780F).
export async function phoneModel() {
  try {
    const v = await navigator.userAgentData.getHighEntropyValues(["model"]);
    return (v.model || "").trim();
  } catch { return ""; }
}

const wsUrl = (path) => `${location.protocol === "https:" ? "wss" : "ws"}://${location.host}${path}`;

// ------------------------------------------------------------------ base com reconexão
class Link extends Emitter {
  constructor() {
    super();
    this.ws = null; this.online = false; this.backoff = 1000; this.timer = null; this.closed = false;
  }
  open() {
    if (this.closed) return;
    let ws;
    try { ws = this.makeSocket(); } catch (e) { this.retry(); return; }
    this.ws = ws;
    ws.onopen = () => { this.backoff = 1000; this.setOnline(true); this.opened(); };
    ws.onmessage = (ev) => { let m; try { m = JSON.parse(ev.data); } catch { return; } this.received(m); };
    ws.onclose = (ev) => {
      this.setOnline(false); clearInterval(this.pinger);
      if (ev.code === 4401) { this.emit("unauthorized"); return; }
      if (ev.code === 4000) { this.emit("replaced"); return; }   // aberto em outra aba/janela: não briga por ela
      this.retry();
    };
    ws.onerror = () => { /* onclose cuida */ };
  }
  retry() {
    clearTimeout(this.timer);
    this.timer = setTimeout(() => this.open(), this.backoff);
    this.backoff = Math.min(this.backoff * 1.8, 15000);
  }
  setOnline(v) { if (this.online !== v) { this.online = v; this.emit("online", v); } }
  send(obj) { if (this.ws && this.ws.readyState === 1) { this.ws.send(JSON.stringify(obj)); return true; } return false; }
  reopen() { this.closed = false; this.backoff = 1000; clearTimeout(this.timer); this.open(); }
  close() { this.closed = true; clearTimeout(this.timer); clearInterval(this.pinger); if (this.ws) this.ws.close(); }
  opened() {}
  received(m) { this.emit(m.type, m); }
}

// REST com a chave (painel) ou o token do aparelho (celular): ajustes e voz são compartilhados.
async function rest(token, method, path, body, raw = false) {
  let res;
  try {
    res = await fetch(path, {
      method, headers: { Authorization: "Bearer " + token, "Content-Type": "application/json" },
      body: body === undefined ? undefined : JSON.stringify(body),
    });
  } catch { throw new Error("Sem conexão com o PC."); }
  if (raw && res.ok) return res.blob();
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(data.error || `O PC respondeu com erro ${res.status}.`);
  return data;
}

const sharedApi = {
  saveSettings(changes) { return this.api("POST", "/api/settings", changes); },
  settings() { return this.api("GET", "/api/settings"); },
  forgetVoice() { return this.api("DELETE", "/api/settings/voiceprint"); },
  sendVoiceprint(vectors) { return this.api("POST", "/api/settings/voiceprint", { vectors }); },
  /** WAV com a voz escolhida no PC (igual no PC e no celular). */
  voiceAudio(text, opts = {}) { return rest(this.authToken(), "POST", "/api/tts", { text, ...opts }, true); },
};

// ------------------------------------------------------------------ PC (administrador)
export class PanelLink extends Link {
  constructor(token) { super(); this.token = token; }
  authToken() { return this.token; }
  makeSocket() { return new WebSocket(wsUrl("/ws/panel"), ["jarvis.auth.v1", "jarvis.key." + this.token]); }
  api(method, path, body) { return rest(this.token, method, path, body); }
  async refresh() { this.emit("state", await this.api("GET", "/api/state")); }
  submit(text, target) { return this.api("POST", "/api/commands", target ? { text, target } : { text }); }
  decide(id, approve) { return this.api("POST", `/api/commands/${id}/confirm`, { approve }); }
  cancel(id) { return this.api("POST", `/api/commands/${id}/cancel`, {}); }
  pairing() { return this.api("POST", "/api/pairing", {}); }
  remote() { return this.api("GET", "/api/remote"); }
  enroll() { return this.api("POST", "/api/voice/enroll", {}); }
  enableRemote() { return this.api("POST", "/api/remote/enable", {}); }
  mic(on) { return this.api("POST", "/api/voice/mic", { on }); }
  emergency(on) { return this.api("POST", on ? "/api/emergency" : "/api/emergency/clear", {}); }
  removeDevice(id) { return this.api("DELETE", `/api/devices/${encodeURIComponent(id)}`); }
}

// ------------------------------------------------------------------ celular (dispositivo)
const enc = new TextEncoder();
const hex = (buf) => [...new Uint8Array(buf)].map((b) => b.toString(16).padStart(2, "0")).join("");
const unhex = (s) => new Uint8Array((s.match(/../g) || []).map((h) => parseInt(h, 16)));

export async function signingKey(token) {
  // igual ao Core: HMAC-SHA256(chave = sha256hex(token), "jarvis-cmd-v1")
  const tokenHash = hex(await crypto.subtle.digest("SHA-256", enc.encode(token)));
  const k1 = await crypto.subtle.importKey("raw", enc.encode(tokenHash), { name: "HMAC", hash: "SHA-256" }, false, ["sign"]);
  const raw = await crypto.subtle.sign("HMAC", k1, enc.encode("jarvis-cmd-v1"));
  return crypto.subtle.importKey("raw", raw, { name: "HMAC", hash: "SHA-256" }, false, ["verify"]);
}

export async function verifyCommand(key, deviceId, msg, now = Date.now() / 1000, skew = 300) {
  if (typeof msg.canon !== "string" || typeof msg.sig !== "string") return "Comando sem assinatura.";
  const good = await crypto.subtle.verify("HMAC", key, unhex(msg.sig), enc.encode(msg.canon));
  if (!good) return "Assinatura do comando inválida. Nada foi executado.";
  let signed;
  try { signed = JSON.parse(msg.canon); } catch { return "Comando malformado."; }
  const same = signed.id === msg.id && signed.device === deviceId && signed.action === msg.action
    && JSON.stringify(Object.entries(signed.params || {}).sort()) === JSON.stringify(Object.entries(msg.params || {}).sort());
  if (!same) return "O comando não confere com a assinatura. Nada foi executado.";
  if (now > signed.expires_at + skew) return "Comando expirado. Nada foi executado.";
  return null;
}

export class PhoneLink extends Link {
  constructor(creds) {
    super(); this.creds = creds; this.done = new Map(); this.keyP = null; this.halted = false; this.pending = new Map();
  }
  authToken() { return this.creds.token; }
  api(method, path, body) { return rest(this.creds.token, method, path, body); }
  static saved() { return store(CRED_KEY); }
  static forget() { store(CRED_KEY, null); }
  static async pair(code, name) {
    let res;
    try {
      res = await fetch("/api/pair", {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ code, name, kind: "android", capabilities: PHONE_CAPS, aliases: [name.toLowerCase().split(" ")[0]] }),
      });
    } catch { throw new Error("Não consegui falar com o PC. Ele está ligado e com o Sexta-Feira aberto?"); }
    const data = await res.json().catch(() => ({}));
    if (res.status !== 201) throw new Error(data.error || `Pareamento recusado (${res.status}).`);
    const creds = { token: data.token, device_id: data.device_id, name };
    store(CRED_KEY, creds);
    return creds;
  }
  makeSocket() { return new WebSocket(wsUrl("/ws/device"), ["jarvis.device.v1", "jarvis.key." + this.creds.token]); }
  opened() {
    this.send({ type: "hello", capabilities: PHONE_CAPS, version: "sexta-pwa-1", controller: true });
    clearInterval(this.pinger);
    this.pinger = setInterval(() => this.send({ type: "ping" }), PING_MS);
  }
  received(m) {
    if (m.type === "welcome") this.halted = !!m.panic;
    else if (m.type === "halt") this.halted = true;
    else if (m.type === "resume") this.halted = false;
    else if (m.type === "command") { this.handleCommand(m); return; }
    else if (m.type === "request_result") {
      const resolve = this.pending.get(m.rid);
      if (resolve) { this.pending.delete(m.rid); resolve(m); }
    }
    this.emit(m.type, m);
  }
  request(text, target) {
    const rid = Math.random().toString(36).slice(2, 10);
    return new Promise((resolve, reject) => {
      if (!this.send({ type: "request", rid, text, target: target || "" })) {
        reject(new Error("Sem conexão com o PC.")); return;
      }
      this.pending.set(rid, resolve);
      setTimeout(() => { if (this.pending.delete(rid)) reject(new Error("O PC não respondeu.")); }, 15000);
    });
  }
  async handleCommand(m) {
    const reply = (ok, detail) => {
      const r = { type: "result", id: m.id, ok, detail };
      this.done.set(m.id, r); this.send(r); this.emit("executed", { action: m.action, params: m.params, ok, detail });
    };
    if (this.done.has(m.id)) { this.send(this.done.get(m.id)); return; }
    if (this.halted) { reply(false, "Modo de emergência: o celular não executa comandos."); return; }
    if (!window.isSecureContext || !crypto.subtle) {
      reply(false, "O app precisa abrir por HTTPS (Tailscale) para conferir a assinatura. Nada foi executado."); return;
    }
    this.keyP ||= signingKey(this.creds.token);
    const problem = await verifyCommand(await this.keyP, this.creds.device_id, m);
    if (problem) { reply(false, problem); return; }
    this.send({ type: "ack", id: m.id });
    try {
      if (m.action === "speak") reply(true, await speak(m.params.text));
      else if (m.action === "notify") reply(true, await notify(m.params.text));
      else reply(false, `Ação «${m.action}» não é suportada pelo app do celular.`);
    } catch (e) { reply(false, e.message); }
  }
}

// Voz do PC: quando disponível, o celular toca o áudio gerado no PC (mesma voz e velocidade dos Ajustes).
let pcVoice = null;
export function usePcVoice(fn) { pcVoice = fn; }
let playing = null;
async function speakWithPc(text) {
  const blob = await pcVoice(text);
  const url = URL.createObjectURL(blob);
  const audio = new Audio(url);
  if (playing) { try { playing.pause(); } catch { /* já parou */ } }
  playing = audio;
  audio.onended = () => URL.revokeObjectURL(url);
  await audio.play();
  return `Falando no celular: ${text}`;
}

export async function speak(text, lang = "pt-BR") {
  if (pcVoice) {
    try { return await speakWithPc(text); } catch { /* PC sem voz ou fora do ar: usa a voz do celular */ }
  }
  return speakLocal(text, lang);
}

function speakLocal(text, lang) {
  const app = nativeApp();
  if (app) {
    return new Promise((resolve, reject) => {
      const id = Math.random().toString(36).slice(2, 10);
      const off = onNative((ev) => {
        if (ev.type !== "speak" || ev.id !== id) return;
        off(); clearTimeout(t);
        if (ev.ok) resolve(`Falando no celular: ${text}`); else reject(new Error("O celular não conseguiu falar."));
      });
      const t = setTimeout(() => { off(); reject(new Error("O celular não começou a falar.")); }, 8000);
      app.speak(text, id);
    });
  }
  return new Promise((resolve, reject) => {
    if (!("speechSynthesis" in window)) { reject(new Error("Este navegador não tem síntese de voz.")); return; }
    const u = new SpeechSynthesisUtterance(text);
    u.lang = lang;
    const voice = speechSynthesis.getVoices().find((v) => v.lang && v.lang.toLowerCase().startsWith("pt"));
    if (voice) u.voice = voice;
    const t = setTimeout(() => reject(new Error("O celular não começou a falar (o app está em segundo plano?).")), 4000);
    u.onstart = () => { clearTimeout(t); resolve(`Falando no celular: ${text}`); };
    u.onerror = (e) => { clearTimeout(t); reject(new Error("Falha na fala: " + (e.error || "desconhecida"))); };
    speechSynthesis.speak(u);
  });
}

export async function notify(text) {
  const app = nativeApp();
  if (app) {
    if (app.notify(text) === "ok") return `Notificação mostrada: ${text}`;
    throw new Error("Notificações bloqueadas para a Sexta-Feira. Abra Ajustes → Permitir notificações.");
  }
  if (!("Notification" in window) || Notification.permission !== "granted") {
    throw new Error("Notificações não permitidas neste celular. Abra o app e toque em «Permitir notificações».");
  }
  const reg = await navigator.serviceWorker.ready;
  await reg.showNotification("Sexta-Feira", { body: text, icon: "icon-192.png", badge: "icon-192.png", tag: "sexta" });
  return `Notificação mostrada: ${text}`;
}

// ------------------------------------------------------------------ texto
export const clock = (ts) => new Date(ts * 1000).toLocaleTimeString("pt-BR", { hour: "2-digit", minute: "2-digit" });
export function ago(ts, now = Date.now() / 1000) {
  const s = Math.max(0, now - ts);
  if (s < 60) return "agora";
  if (s < 3600) return `há ${Math.round(s / 60)} min`;
  if (s < 86400) return `há ${Math.round(s / 3600)} h`;
  return `há ${Math.round(s / 86400)} d`;
}
export function greeting(date = new Date()) {
  const h = date.getHours();
  return h < 5 ? "Boa madrugada" : h < 12 ? "Bom dia" : h < 18 ? "Boa tarde" : "Boa noite";
}
export function escapeHtml(s) {
  return String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
}
export const prefersReducedMotion = () => matchMedia("(prefers-reduced-motion: reduce)").matches;

Object.assign(PanelLink.prototype, sharedApi);
Object.assign(PhoneLink.prototype, sharedApi);
