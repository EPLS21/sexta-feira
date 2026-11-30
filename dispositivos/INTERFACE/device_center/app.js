"use strict";
/* JARVIS Device Center. Sem innerHTML: todo texto entra via textContent. */

const STATUS = {
  pending_confirmation: "Aguardando confirmação",
  queued: "Na fila",
  sent: "Enviado",
  acked: "Recebido pelo dispositivo",
  done: "Concluído",
  failed: "Falhou",
  rejected: "Não executado",
  cancelled: "Cancelado",
  expired: "Expirado",
};
const KIND = { windows: "Windows", android: "Android" };
const NS = "http://www.w3.org/2000/svg";
const MIN_SLOTS = 3;

const $ = (sel, root = document) => root.querySelector(sel);
const app = { token: null, data: null, ws: null, wsOpen: false, skew: 0, target: "auto", retry: null, pairTimer: null };

function el(tag, props = {}, ...kids) {
  const node = document.createElement(tag);
  for (const [k, v] of Object.entries(props)) {
    if (k === "class") node.className = v;
    else if (k === "text") node.textContent = v;
    else if (k.startsWith("on")) node.addEventListener(k.slice(2), v);
    else node.setAttribute(k, v);
  }
  node.append(...kids);
  return node;
}
function svgEl(tag, attrs = {}, ...kids) {
  const node = document.createElementNS(NS, tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (k === "text") node.textContent = v; else node.setAttribute(k, v);
  }
  node.append(...kids);
  return node;
}
function store(action, key, value) {
  try { return action === "get" ? sessionStorage.getItem(key) : action === "set" ? sessionStorage.setItem(key, value) : sessionStorage.removeItem(key); }
  catch { return null; }
}

/* ---------------------------------------------------------------- API */
async function api(path, options = {}) {
  const res = await fetch(path, {
    ...options,
    headers: { "Content-Type": "application/json", Authorization: `Bearer ${app.token}`, ...(options.headers || {}) },
  });
  if (res.status === 401) { showLogin("Token inválido. Confira CONFIG\\admin_token.txt."); throw new Error("401"); }
  const body = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(body.error || `Erro ${res.status}`);
  // Sem WebSocket não há atualização "empurrada": depois de uma ação, busca o estado na hora.
  if (options.method && options.method !== "GET" && !app.wsOpen) refresh();
  return body;
}
async function refresh() {
  try { setState(await api("/api/state")); } catch { /* sem conexão ou sem login */ }
}

function setState(data) {
  app.data = data;
  app.skew = data.server_time * 1000 - Date.now();
  render();
}
const serverNow = () => Date.now() + app.skew;

/* ----------------------------------------------------------- conexão */
function connect() {
  clearTimeout(app.retry);
  if (app.ws) { app.ws.onclose = null; app.ws.close(); }
  const proto = location.protocol === "https:" ? "wss" : "ws";
  const ws = new WebSocket(`${proto}://${location.host}/ws/panel`, ["jarvis.auth.v1", `jarvis.key.${app.token}`]);
  app.ws = ws;
  ws.onopen = () => { app.wsOpen = true; render(); };
  ws.onmessage = (ev) => { try { const msg = JSON.parse(ev.data); if (msg.type === "state") setState(msg); } catch { /* ignora */ } };
  ws.onclose = () => { app.wsOpen = false; render(); app.retry = setTimeout(connect, 2500); };
}
async function poll() {
  if (app.wsOpen || !app.token) return;
  try { setState(await api("/api/state")); } catch { /* sem conexão */ }
}

/* ------------------------------------------------------------ render */
function relative(ts) {
  if (!ts) return "nunca conectou";
  const secs = Math.max(0, Math.round((serverNow() - ts * 1000) / 1000));
  if (secs < 10) return "agora";
  if (secs < 60) return `há ${secs} s`;
  if (secs < 3600) return `há ${Math.round(secs / 60)} min`;
  if (secs < 86400) return `há ${Math.round(secs / 3600)} h`;
  return new Date(ts * 1000).toLocaleDateString("pt-BR");
}

function render() {
  const d = app.data;
  const core = $("#core-status");
  core.textContent = app.wsOpen ? "Núcleo conectado" : "Reconectando ao núcleo…";
  core.className = "pill " + (app.wsOpen ? "ok" : "warn");
  const ai = $("#ai-status");
  if (!d) return;
  if (!d.ai.enabled) { ai.textContent = "IA local desativada"; ai.className = "pill"; }
  else if (d.ai.online === true) { ai.textContent = `IA local pronta (${d.ai.model})`; ai.className = "pill ok"; }
  else if (d.ai.online === false) { ai.textContent = "IA local offline"; ai.className = "pill warn"; }
  else { ai.textContent = "IA local: verificando"; ai.className = "pill"; }
  $("#panic-banner").hidden = !d.panic;
  renderNetwork(d.devices);
  renderDeviceList(d.devices);
  renderTargets(d.devices);
  renderHistory(d.commands, d.devices);
}

function icon(kind) {
  const g = svgEl("g", { class: "icon" });
  if (kind === "android") {
    g.append(svgEl("rect", { x: -8, y: -13, width: 16, height: 26, rx: 3 }), svgEl("path", { d: "M-2 9h4" }));
  } else {
    g.append(svgEl("rect", { x: -13, y: -10, width: 26, height: 17, rx: 2 }), svgEl("path", { d: "M-6 12h12M0 7v5" }));
  }
  return g;
}

function renderNetwork(devices) {
  const links = $("#net-links"), nodes = $("#net-nodes");
  links.replaceChildren(); nodes.replaceChildren();
  const slots = Math.max(MIN_SLOTS, devices.length);
  const cx = 320, cy = 220, radius = 168;
  for (let i = 0; i < slots; i++) {
    const a = (-90 + (360 / slots) * i) * Math.PI / 180;
    const x = cx + radius * Math.cos(a), y = cy + radius * Math.sin(a);
    const dev = devices[i];
    if (dev) {
      const on = dev.online;
      const inner = 62, ix = cx + inner * Math.cos(a), iy = cy + inner * Math.sin(a);
      links.append(svgEl("line", { class: "link" + (on ? " on" : ""), x1: ix.toFixed(1), y1: iy.toFixed(1),
        x2: (cx + (radius - 30) * Math.cos(a)).toFixed(1), y2: (cy + (radius - 30) * Math.sin(a)).toFixed(1) }));
      // rótulos do lado de fora do círculo, para a linha até o núcleo nunca atravessar o texto
      const above = Math.sin(a) < -0.5;
      const g = svgEl("g", { class: "node" + (on ? " on" : ""), transform: `translate(${x.toFixed(1)} ${y.toFixed(1)})` },
        svgEl("circle", { class: "node-ring", r: 30 }), icon(dev.kind),
        svgEl("text", { class: "node-name", y: above ? -56 : 54, text: dev.name.length > 16 ? dev.name.slice(0, 15) + "…" : dev.name }),
        svgEl("text", { class: "node-state", y: above ? -40 : 71, text: on ? "Online" : "Offline" }));
      nodes.append(g);
    } else {
      const g = svgEl("g", { class: "node ghost", tabindex: 0, role: "button", "aria-label": "Parear dispositivo",
        transform: `translate(${x.toFixed(1)} ${y.toFixed(1)})` },
        svgEl("circle", { class: "node-ring", r: 30 }),
        svgEl("path", { class: "icon", d: "M-8 0h16M0 -8v16" }),
        svgEl("text", { class: "node-name", y: 54, text: "Parear" }));
      g.addEventListener("click", openPairing);
      g.addEventListener("keydown", (e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); openPairing(); } });
      nodes.append(g);
    }
  }
  $("#network").setAttribute("aria-label", devices.length
    ? "Dispositivos: " + devices.map((d) => `${d.name} ${d.online ? "online" : "offline"}`).join(", ")
    : "Nenhum dispositivo pareado");
}

function renderDeviceList(devices) {
  const list = $("#device-list");
  list.replaceChildren();
  if (!devices.length) {
    list.append(el("li", { class: "empty-row" }, "Nenhum dispositivo pareado. Use “Parear dispositivo” para começar."));
    return;
  }
  for (const d of devices) {
    const queue = d.queued ? ` · ${d.queued} na fila` : "";
    list.append(el("li", { class: d.online ? "on" : "" },
      el("span", { class: "dot" }),
      el("span", { class: "name", text: d.name }),
      el("span", { class: "status", text: d.online ? "Online" : "Offline" }),
      el("span", { class: "meta", text: `${KIND[d.kind] || d.kind} · ${d.last_seen ? "visto " + relative(d.last_seen) : "nunca conectou"}${queue}` }),
      el("button", { class: "ghost", type: "button", "aria-label": `Remover ${d.name}`, text: "Remover", onclick: () => removeDevice(d) })));
  }
}

function renderTargets(devices) {
  const box = $("#targets");
  const keep = box.querySelector("legend");
  box.replaceChildren(keep);
  if (app.target !== "auto" && !devices.some((d) => d.id === app.target)) app.target = "auto";
  const options = [{ id: "auto", name: "Automático" }, ...devices];
  for (const o of options) {
    const input = el("input", { type: "radio", name: "target", value: o.id });
    input.checked = app.target === o.id;
    input.addEventListener("change", () => { app.target = o.id; });
    box.append(el("label", { class: "target" }, input, el("span", { text: o.name })));
  }
}

function renderHistory(commands, devices) {
  const ol = $("#history");
  ol.replaceChildren();
  $("#history-empty").hidden = commands.length > 0;
  for (const c of commands) {
    const confirm = c.status === "pending_confirmation";
    const actions = el("div", { class: "cmd-actions" });
    if (confirm) {
      actions.append(el("button", { type: "button", text: "Confirmar", onclick: () => decide(c, true) }),
                     el("button", { type: "button", class: "ghost", text: "Recusar", onclick: () => decide(c, false) }));
    } else if (c.status === "queued") {
      actions.append(el("button", { type: "button", class: "ghost", text: "Cancelar", onclick: () => cancelCmd(c) }));
    }
    const cand = (c.result && c.result.candidates) || [];
    for (const id of cand) {
      const dev = devices.find((d) => d.id === id);
      if (dev) actions.append(el("button", { type: "button", class: "ghost", text: `Enviar para ${dev.name}`, onclick: () => resend(c, dev) }));
    }
    const meta = [c.summary !== "—" ? c.summary : null, c.target_name ? `em ${c.target_name}` : null,
                  c.source === "ia" ? "interpretado pela IA" : null].filter(Boolean).join(" · ");
    ol.append(el("li", { class: "cmd" + (confirm ? " confirm" : "") },
      el("div", { class: "cmd-top" },
        el("span", { class: "cmd-text", text: `“${c.text}”` }),
        el("span", { class: "cmd-time", text: new Date(c.created_at * 1000).toLocaleTimeString("pt-BR") })),
      meta ? el("div", { class: "cmd-meta", text: meta }) : "",
      el("span", { class: `badge ${c.status}`, text: STATUS[c.status] || c.status }),
      confirm ? el("p", { class: "cmd-detail", text: "Ação sensível: ela só é enviada depois da sua confirmação." }) : "",
      c.result && c.result.detail ? el("p", { class: "cmd-detail", text: c.result.detail }) : "",
      actions.children.length ? actions : ""));
  }
}

/* ------------------------------------------------------------- ações */
function feedback(text, kind = "") {
  const p = $("#feedback");
  p.textContent = text;
  p.className = "feedback " + kind;
}

async function sendCommand(text, target) {
  const body = { text };
  if (target && target !== "auto") body.target = target;
  return api("/api/commands", { method: "POST", body: JSON.stringify(body) });
}

$("#console").addEventListener("submit", async (ev) => {
  ev.preventDefault();
  const input = $("#cmd-text");
  const text = input.value.trim();
  if (!text) { feedback("Escreva o que o JARVIS deve fazer.", "bad"); return; }
  $("#send").disabled = true;
  try {
    const cmd = await sendCommand(text, app.target);
    if (cmd.status === "rejected") { feedback(cmd.result.detail, "bad"); }
    else {
      input.value = "";
      const where = cmd.target_name ? ` em ${cmd.target_name}` : "";
      feedback(`${STATUS[cmd.status]}: ${cmd.summary}${where}.`, cmd.status === "pending_confirmation" ? "" : "good");
    }
  } catch (err) { if (err.message !== "401") feedback(err.message, "bad"); }
  finally { $("#send").disabled = false; input.focus(); }
});

async function decide(cmd, approve) {
  try { await api(`/api/commands/${cmd.id}/confirm`, { method: "POST", body: JSON.stringify({ approve }) }); }
  catch (err) { if (err.message !== "401") feedback(err.message, "bad"); }
}
async function cancelCmd(cmd) {
  try { await api(`/api/commands/${cmd.id}/cancel`, { method: "POST", body: "{}" }); }
  catch (err) { if (err.message !== "401") feedback(err.message, "bad"); }
}
async function resend(cmd, dev) {
  try { await sendCommand(cmd.text, dev.id); }
  catch (err) { if (err.message !== "401") feedback(err.message, "bad"); }
}
async function removeDevice(dev) {
  if (!confirm(`Remover «${dev.name}»? O token dele deixa de funcionar e os comandos pendentes são cancelados.`)) return;
  try { await api(`/api/devices/${encodeURIComponent(dev.id)}`, { method: "DELETE" }); }
  catch (err) { if (err.message !== "401") feedback(err.message, "bad"); }
}

$("#emergency").addEventListener("click", async () => {
  try { await api("/api/emergency", { method: "POST", body: "{}" }); feedback("Emergência acionada: comandos pendentes cancelados e envio bloqueado.", "bad"); }
  catch (err) { if (err.message !== "401") feedback(err.message, "bad"); }
});
$("#panic-clear").addEventListener("click", async () => {
  try { await api("/api/emergency/clear", { method: "POST", body: "{}" }); feedback("Envio de comandos liberado.", "good"); }
  catch (err) { if (err.message !== "401") feedback(err.message, "bad"); }
});

/* --------------------------------------------------------- pareamento */
async function openPairing() {
  const dlg = $("#pair-dialog");
  $("#pair-code").textContent = "…";
  $("#pair-url").textContent = location.origin;
  $("#pair-timer").textContent = "—";
  if (!dlg.open) dlg.showModal();
  try {
    const p = await api("/api/pairing", { method: "POST", body: "{}" });
    $("#pair-code").textContent = p.code;
    clearInterval(app.pairTimer);
    const tick = () => {
      const left = Math.max(0, Math.round(p.expires_at - serverNow() / 1000));
      $("#pair-timer").textContent = left > 0 ? `${Math.floor(left / 60)}:${String(left % 60).padStart(2, "0")}` : "expirou. Feche e gere outro";
    };
    tick(); app.pairTimer = setInterval(tick, 1000);
  } catch (err) { $("#pair-code").textContent = "Erro"; if (err.message !== "401") feedback(err.message, "bad"); }
}
$("#pair-btn").addEventListener("click", openPairing);
$("#pair-dialog").addEventListener("close", () => clearInterval(app.pairTimer));

/* -------------------------------------------------------------- login */
function showLogin(message = "") {
  store("remove", "jarvis.token");
  app.token = null;
  if (app.ws) { app.ws.onclose = null; app.ws.close(); }
  $("#login-error").textContent = message;
  const dlg = $("#login-dialog");
  if (!dlg.open) dlg.showModal();
  $("#login-token").focus();
}
$("#login-dialog").addEventListener("cancel", (e) => e.preventDefault());
$("#login-form").addEventListener("submit", (e) => {
  e.preventDefault();
  app.token = $("#login-token").value.trim();
  $("#login-token").value = "";
  store("set", "jarvis.token", app.token);
  $("#login-dialog").close();
  start();
});

async function start() {
  connect();
  try { setState(await api("/api/state")); } catch { /* showLogin já foi chamado em caso de 401 */ }
}

(function boot() {
  const m = location.hash.match(/token=([^&]+)/);
  if (m) { app.token = decodeURIComponent(m[1]); store("set", "jarvis.token", app.token); history.replaceState(null, "", location.pathname); }
  else app.token = store("get", "jarvis.token");
  setInterval(() => { if (app.data) render(); }, 15000);
  setInterval(poll, 4000);
  if (app.token) start(); else showLogin();
})();
