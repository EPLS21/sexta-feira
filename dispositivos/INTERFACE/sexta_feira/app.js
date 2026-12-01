// Sexta-Feira — interface única: janela do PC (/app/) e app do celular (/m/).
import {
  PanelLink, PhoneLink, STATUS, STATUS_TONE, readHash, clearHash, guessPhoneName, phoneModel, nativeApp, onNative,
  speak, usePcVoice, clock, ago, greeting, escapeHtml as esc, prefersReducedMotion,
} from "./core.js";
import { Orb } from "./orb.js";

const $ = (s, r = document) => r.querySelector(s);
const $$ = (s, r = document) => [...r.querySelectorAll(s)];
const app = $("#app");
const MODE = location.pathname.startsWith("/m") ? "phone" : "pc";
app.dataset.mode = MODE;

const prefs = (() => { try { return JSON.parse(localStorage.getItem("sexta.prefs") || "{}"); } catch { return {}; } })();
const savePrefs = () => { try { localStorage.setItem("sexta.prefs", JSON.stringify(prefs)); } catch { /* sem memória */ } };

const reduced = () => !!prefs.reduced || prefersReducedMotion();
app.classList.toggle("reduced", !!prefs.reduced);
const orb = new Orb($("#orb"), { reduced: reduced() });
window.sextaOrb = orb; // usado pelo teste de desempenho

let link = null;
let state = { devices: [], commands: [], panic: false, ai: {} };
let target = "auto";
const known = new Map();          // id -> status (para animar novos e avisar mudanças)
let firstState = true;
let listening = false;
let replacedHere = false;       // celular: a conexão foi assumida por outra aba/janela
let restAlive = 0;               // última consulta ao núcleo que funcionou (plano B sem WebSocket)
const connected = () => !!link && (link.online || Date.now() - restAlive < 7000);

// ------------------------------------------------------------------ navegação
const TITLES = { home: "Início", functions: "Funções", voice: "Voz", music: "Música", devices: "Aparelhos",
  history: "Histórico", phone: "Conectar celular", settings: "Ajustes" };
function show(page) {
  $$(".page").forEach((p) => p.classList.toggle("active", p.dataset.page === page));
  $$(".nav").forEach((b) => (b.dataset.page === page ? b.setAttribute("aria-current", "page") : b.removeAttribute("aria-current")));
  $("#pageTitle").textContent = TITLES[page] || "";
  // cascata de entrada: cada bloco da página entra um pouco depois do anterior
  $$(`.page[data-page="${page}"] .s, .page[data-page="${page}"] .st-card, .page[data-page="${page}"] .fn, .page[data-page="${page}"] .prov`)
    .forEach((el, i) => el.style.setProperty("--i", Math.min(i, 14)));
  moveGlow();
  if (page === "phone") loadRemote();
}
function moveGlow() {
  const btn = $(".nav[aria-current='page']");
  if (btn && btn.offsetParent) $("#railGlow").style.setProperty("--y", btn.offsetTop + "px");
}
$$(".nav").forEach((b) => b.addEventListener("click", () => show(b.dataset.page)));
$$("[data-goto]").forEach((b) => b.addEventListener("click", () => show(b.dataset.goto)));
addEventListener("resize", moveGlow);
requestAnimationFrame(moveGlow);

// ------------------------------------------------------------------ avisos
function toast(text, tone = "") {
  const el = document.createElement("div");
  el.className = "toast " + tone;
  el.textContent = text;
  $("#toasts").prepend(el);
  setTimeout(() => { el.classList.add("out"); el.addEventListener("animationend", () => el.remove(), { once: true }); }, 4200);
  while ($("#toasts").children.length > 4) $("#toasts").lastElementChild.remove();
}

// ------------------------------------------------------------------ estado -> tela
const name = () => ((state.settings && state.settings.call_name) || prefs.name || "").trim() || "senhor";
function setLine(text, tone = "") {
  const el = $("#stateLine");
  el.textContent = text;
  el.className = "state " + tone;
}
function idleLine() {
  if (replacedHere) return setLine("A Sexta-Feira está aberta em outra aba ou janela deste celular. Toque aqui para usar nesta.", "bad");
  if (!connected()) return setLine("Sem conexão com o núcleo. Tentando de novo…", "bad");
  if (state.panic) return setLine("Modo de emergência ativo: nenhum comando é enviado.", "bad");
  setLine(MODE === "pc" ? "Estou aqui. Diga “Sexta-Feira” ou escreva um pedido abaixo."
    : "Toque no microfone ou escreva um pedido para os seus aparelhos.");
}
function renderHello() { $("#hello").textContent = `${greeting()}, ${name()}.`; }

function chips() {
  const core = $("#chipCore");
  const on = connected();
  core.className = "chip " + (on ? "ok" : "bad");
  core.querySelector(".dot").classList.toggle("live", !!on);
  core.lastElementChild.textContent = on ? (MODE === "pc" ? "Núcleo conectado" : "Conectado ao PC") : "Sem conexão";
  const ai = state.ai || {};
  const chip = $("#chipAi");
  const [txt, tone] = !ai.enabled ? ["IA local desativada", ""] : ai.online === true ? ["IA local conectada", "ok"]
    : ai.online === false ? ["IA local offline", "warn"] : ["IA local: verificando", ""];
  chip.className = "chip " + tone;
  chip.lastElementChild.textContent = txt;
}

const ICONS = {
  windows: '<svg viewBox="0 0 24 24"><rect x="3" y="4" width="18" height="12" rx="1.6"/><path d="M8 20h8M12 16v4"/></svg>',
  android: '<svg viewBox="0 0 24 24"><rect x="7" y="2.5" width="10" height="19" rx="2.2"/><path d="M11 18.5h2"/></svg>',
};
const CAP_LABEL = {
  open_project: "projetos", open_app: "apps", search_files: "arquivos", open_file: "abrir arquivos", window: "janelas",
  close_window: "fechar janela", close_app: "fechar apps", close_all_windows: "fechar tudo",
  lock_screen: "bloquear", shutdown_pc: "desligar", notify: "notificar", speak: "falar",
};

function devStatus(d) {
  if (d.online) return d.queued ? `Online · ${d.queued} na fila` : "Online";
  const seen = d.last_seen ? `visto ${ago(d.last_seen, state.server_time)}` : "nunca conectou";
  return `Offline · ${seen}` + (d.queued ? ` · ${d.queued} na fila` : "");
}

function renderDevices() {
  const devs = state.devices || [];
  $("#miniDevices").innerHTML = devs.length ? devs.map((d) => `
    <li><i class="dot ${d.online ? "ok live" : ""}"></i><span class="name">${esc(d.name)}</span><span class="st">${d.online ? "Online" : "Offline"}</span></li>`).join("")
    : `<li class="empty">Nenhum aparelho conectado ainda.</li>`;
  const cards = devs.map((d) => `
    <article class="card ${d.online ? "online" : ""}">
      <div class="icon">${ICONS[d.kind] || ICONS.android}</div>
      <div><h3>${esc(d.name)}</h3><div class="meta">${esc(devStatus(d))}</div></div>
      <div class="caps">${(d.capabilities || []).map((c) => `<span class="tag">${esc(CAP_LABEL[c] || c)}</span>`).join("")}</div>
      ${MODE === "pc" && !d.online ? `<button class="btn remove" data-remove="${esc(d.id)}">Remover</button>` : ""}
    </article>`).join("");
  $("#deviceCards").innerHTML = cards + (MODE === "pc"
    ? `<button class="card add" data-goto-phone><div class="icon">${ICONS.android}</div><div><h3>Conectar celular</h3><div class="meta">Pelo QR Code</div></div></button>` : "");
  const add = $("[data-goto-phone]");
  if (add) add.addEventListener("click", () => show("phone"));
}
// Remover um aparelho offline: o primeiro toque pede confirmação, o segundo remove.
$("#deviceCards").addEventListener("click", async (e) => {
  const b = e.target.closest("[data-remove]");
  if (!b) return;
  if (b.dataset.armed !== "1") {
    b.dataset.armed = "1"; b.textContent = "Toque de novo para remover"; b.classList.add("warn");
    setTimeout(() => { if (b.isConnected) { b.dataset.armed = ""; b.textContent = "Remover"; b.classList.remove("warn"); } }, 4000);
    return;
  }
  b.disabled = true;
  try { await link.removeDevice(b.dataset.remove); toast("Aparelho removido.", "ok"); await link.refresh(); }
  catch (err) { toast(err.message, "bad"); b.disabled = false; }
});

function renderTargets() {
  const opts = [["auto", "Automático"], ...(state.devices || []).map((d) => [d.id, d.name])];
  if (!opts.some(([v]) => v === target)) target = "auto";
  $("#targets").innerHTML = opts.map(([v, l]) =>
    `<button type="button" class="target" role="radio" aria-checked="${v === target}" data-target="${esc(v)}">${esc(l)}</button>`).join("");
}
$("#targets").addEventListener("click", (e) => {
  const b = e.target.closest("[data-target]");
  if (!b) return;
  target = b.dataset.target;
  $$(".target").forEach((x) => x.setAttribute("aria-checked", String(x === b)));
});

function commandHtml(c, fresh) {
  const tone = STATUS_TONE[c.status] || "";
  const devs = Object.fromEntries((state.devices || []).map((d) => [d.id, d]));
  const meta = [c.summary && c.summary !== "—" ? c.summary : "", c.target_name ? `em ${c.target_name}` : "",
    c.origin && c.origin !== "panel" && devs[c.origin] ? `pedido pelo ${devs[c.origin].name}` : "",
    c.source === "ia" ? "entendido pela IA" : ""].filter(Boolean).join(" · ");
  const detail = c.status === "pending_confirmation"
    ? (MODE === "pc" ? "Ação sensível: só é enviada depois da sua confirmação." : "Ação sensível: confirme no PC.")
    : (c.result && c.result.detail) || "";
  const acts = [];
  if (MODE === "pc" && c.status === "pending_confirmation") {
    acts.push(`<button class="btn warn" data-act="yes" data-id="${esc(c.id)}">Confirmar</button>`,
      `<button class="btn" data-act="no" data-id="${esc(c.id)}">Recusar</button>`);
  }
  if (MODE === "pc" && c.status === "queued") acts.push(`<button class="btn" data-act="cancel" data-id="${esc(c.id)}">Cancelar</button>`);
  for (const id of (c.result && c.result.candidates) || []) {
    if (devs[id]) acts.push(`<button class="btn" data-act="resend" data-id="${esc(c.id)}" data-to="${esc(id)}">Enviar para ${esc(devs[id].name)}</button>`);
  }
  return `<li class="item ${fresh ? "enter" : ""}" data-id="${esc(c.id)}">
    <div class="row1"><span class="q">“${esc(c.text)}”</span><time>${clock(c.created_at)}</time></div>
    ${meta ? `<div class="meta">${esc(meta)}</div>` : ""}
    <div class="status ${tone}">${esc(STATUS[c.status] || c.status)}</div>
    ${detail ? `<div class="detail">${esc(detail)}</div>` : ""}
    ${acts.length ? `<div class="actions">${acts.join("")}</div>` : ""}
  </li>`;
}

function renderHistory() {
  const cmds = state.commands || [];
  const html = cmds.map((c) => commandHtml(c, !firstState && !known.has(c.id))).join("");
  $("#history").innerHTML = html || `<li class="empty">Nenhum pedido ainda. Escreva ou fale na barra abaixo.</li>`;
  $("#lastCommand").innerHTML = cmds.length ? `<ol class="history">${commandHtml(cmds[0], false)}</ol>`
    : `<p class="empty">Nenhum pedido ainda.</p>`;
}

function noticeChanges() {
  for (const c of state.commands || []) {
    const before = known.get(c.id);
    if (!firstState && before && before !== c.status) {
      if (c.status === "done") { toast(`Concluído: ${c.summary}`, "ok"); orb.setState("ok"); later(idleOrb, 1400); }
      else if (["failed", "lost", "expired"].includes(c.status)) {
        toast(`${STATUS[c.status]}: ${(c.result && c.result.detail) || c.summary}`, "bad"); orb.setState("bad"); later(idleOrb, 1600);
      }
      if (voiceIds.has(c.id) && ["done", "failed", "lost", "expired", "cancelled"].includes(c.status)) {
        voiceIds.delete(c.id);
        say(c.status === "done" ? "Pronto." : `Não deu certo. ${(c.result && c.result.detail) || STATUS[c.status]}`);
      }
    }
    known.set(c.id, c.status);
  }
}

let laterT = 0;
function later(fn, ms) { clearTimeout(laterT); laterT = setTimeout(fn, ms); }
function idleOrb() {
  if (listening) return;
  orb.setState(!connected() ? "offline" : state.panic ? "bad" : "idle");
  idleLine();
}

function onState(s) {
  state = s;
  noticeChanges();
  chips(); renderDevices(); renderTargets(); renderHistory(); renderSettings(); renderDash();
  const halt = $("#haltBtn");
  halt.setAttribute("aria-pressed", String(!!state.panic));
  $("#haltLabel").textContent = state.panic ? "Liberar" : "Parar tudo";
  if (!listening && orb.state !== "ok" && orb.state !== "bad") idleOrb();
  firstState = false;
}

// ------------------------------------------------------------------ ações
$("#history").addEventListener("click", act);
$("#lastCommand").addEventListener("click", act);
async function act(e) {
  const b = e.target.closest("[data-act]");
  if (!b) return;
  b.disabled = true;
  const c = (state.commands || []).find((x) => x.id === b.dataset.id);
  try {
    if (b.dataset.act === "yes") await link.decide(b.dataset.id, true);
    else if (b.dataset.act === "no") await link.decide(b.dataset.id, false);
    else if (b.dataset.act === "cancel") await link.cancel(b.dataset.id);
    else if (b.dataset.act === "resend" && c) await submit(c.text, b.dataset.to);
    if (MODE === "pc") await link.refresh();
  } catch (err) { toast(err.message, "bad"); b.disabled = false; }
}

// Celular: quando o pedido foi falado, a Sexta-Feira responde falando no próprio celular.
const voiceIds = new Set();
const forSpeech = (t) => String(t || "").replace(/[«»“”]/g, "");
function say(text) {
  if (MODE !== "phone" || !text) return;
  speak(forSpeech(text)).catch(() => {});
}

async function submit(text, to = target, spoken = false) {
  text = text.replace(/^\s*(sexta[\s-]?feira|jarvis)[,.!\s]*/i, "").trim();
  if (!text) { toast("Escreva ou fale o que a Sexta-Feira deve fazer.", "bad"); return; }
  orb.setState("thinking");
  setLine("Entendendo o pedido…");
  $("#sendBtn").disabled = true;
  try {
    const dest = to === "auto" ? "" : to;
    const r = MODE === "pc" ? await link.submit(text, dest) : await link.request(text, dest);
    const status = r.status;
    if (status === "rejected") {
      const detail = (r.result && r.result.detail) || r.detail || "Não consegui fazer isso.";
      setLine(detail, "bad"); orb.setState("bad"); later(idleOrb, 2600);
      if (spoken) say(detail);
    } else if (status === "done" || status === "failed") {
      // a própria Sexta-Feira respondeu (horas, clima, timers, sorteios...)
      const detail = (r.result && r.result.detail) || r.detail || "Pronto.";
      $("#cmdInput").value = "";
      setLine(detail, status === "done" ? "ok" : "bad");
      orb.setState(status === "done" ? "ok" : "bad"); later(idleOrb, 3200);
      if (spoken) say(detail);
    } else {
      if (spoken) {
        const where = r.target_name ? ` no ${r.target_name}` : "";
        say(status === "pending_confirmation" ? `Preciso que você confirme no PC: ${r.summary}.` : `Certo. ${r.summary}${where}.`);
        if (r.id) voiceIds.add(r.id);  // fala de novo quando o PC terminar (ou recusar)
      }
      $("#cmdInput").value = "";
      const where = r.target_name ? ` em ${r.target_name}` : "";
      setLine(status === "pending_confirmation"
        ? (MODE === "pc" ? `Preciso da sua confirmação: ${r.summary}${where}.` : `Confirme no PC: ${r.summary}${where}.`)
        : `${STATUS[status] || status}: ${r.summary}${where}.`, status === "pending_confirmation" ? "" : "ok");
      orb.setState(status === "pending_confirmation" ? "thinking" : "ok");
      later(idleOrb, 2600);
    }
    if (MODE === "pc") link.refresh().catch(() => {});
  } catch (err) {
    setLine(err.message, "bad"); orb.setState("bad"); later(idleOrb, 2600);
    if (spoken) say(err.message);
  } finally { $("#sendBtn").disabled = false; }
}
$("#dock").addEventListener("submit", (e) => { e.preventDefault(); submit($("#cmdInput").value); });

$("#haltBtn").addEventListener("click", async () => {
  try { await link.emergency(!state.panic); await link.refresh(); } catch (err) { toast(err.message, "bad"); }
});

// ------------------------------------------------------------------ voz
function setListening(on) {
  listening = on;
  $("#micBtn").setAttribute("aria-pressed", String(on));
  if (on) { orb.setState("listening"); setLine(MODE === "pc" ? "Ouvindo. Diga “Sexta-Feira” e o pedido." : "Ouvindo…", "listening"); }
  else idleOrb();
}
function heard(text) {
  const el = $("#heard");
  el.textContent = text ? `“${text}”` : "";
  el.classList.remove("on"); void el.offsetWidth; el.classList.add("on");
}

// PC: o microfone é do programa (Python, reconhecimento offline). A interface só liga/desliga e mostra.
function onVoice(m) {
  if (m.kind === "listening") setListening(true);
  else if (m.kind === "partial") {
    heard(m.text); orb.voice(0.9);
    if ($(".page.active[data-page='voice']")) $("#micNote").textContent = `Ouvindo: “${m.text}”`;
  }
  else if (m.kind === "warn") { toast(m.text, "bad"); if (MODE === "pc") $("#micNote").textContent = m.text; }
  else if (m.kind === "armed") { setLine(`Às suas ordens, ${name()}.`, "listening"); orb.setState("listening"); }
  else if (m.kind === "not_owner") { heard(m.text); setLine("Não reconheci a sua voz: ignorei.", ""); }
  else if (m.kind === "enroll") {
    const box = $("#ownerNote");
    if (m.text === "done") { delete box.dataset.busy; box.textContent = "Pronto! Sua voz foi gravada."; toast("Sua voz foi gravada.", "ok"); }
    else {
      const [n, prompt, hint] = m.text.split("|");
      box.dataset.busy = "1";
      box.textContent = (hint ? hint + " " : "") + `Diga: “${prompt}” (${n} gravadas)`;
    }
  }
  else if (m.kind === "command") { heard(m.text); setLine("Entendendo o pedido…"); orb.setState("thinking"); }
  else if (m.kind === "cancelled") { heard(""); setLine("Cancelado."); }
  else if (m.kind === "error") { setListening(false); toast(m.text, "bad"); setLine(m.text, "bad"); }
  else if (m.kind === "stopped") setListening(false);
}

// app Android: reconhecimento de voz do próprio sistema
let nativeListening = false;
onNative((ev) => {
  if (ev.type !== "listen") return;
  if (ev.state === "start") { nativeListening = true; setListening(true); }
  else if (ev.state === "partial") { heard(ev.text); orb.voice(0.9); }
  else if (ev.state === "level") orb.voice(Math.max(0, Math.min(1, (ev.level + 2) / 12)));
  else if (ev.state === "final") { nativeListening = false; setListening(false); heard(ev.text); submit(ev.text, target, true); }
  else if (ev.state === "error") { nativeListening = false; setListening(false); toast(ev.text, "bad"); }
});

// celular: reconhecimento do próprio navegador (Chrome/Android), um pedido por toque.
let rec = null;
function phoneMic() {
  const app = nativeApp();
  if (app) {
    if (nativeListening) { app.stopListening(); return; }
    app.listen();
    return;
  }
  const SR = window.SpeechRecognition || window.webkitSpeechRecognition;
  if (!SR) { toast("Este navegador não tem reconhecimento de voz. Use o Chrome.", "bad"); return; }
  if (rec) { rec.stop(); return; }
  rec = new SR();
  rec.lang = "pt-BR"; rec.interimResults = true; rec.maxAlternatives = 1;
  rec.onstart = () => setListening(true);
  rec.onresult = (e) => {
    const r = e.results[e.results.length - 1];
    heard(r[0].transcript); orb.voice(0.9);
    if (r.isFinal) { rec.stop(); submit(r[0].transcript, target, true); }
  };
  rec.onerror = (e) => toast(e.error === "not-allowed" ? "Permita o microfone para este app." : "Não entendi. Tente de novo.", "bad");
  rec.onend = () => { rec = null; setListening(false); };
  rec.start();
}

$("#micBtn").addEventListener("click", async () => {
  if (MODE === "phone") { phoneMic(); return; }
  try {
    const r = await link.mic(!listening);
    setListening(!!r.listening);
    if (r.message) toast(r.message, r.listening ? "" : "bad");
  } catch (err) { toast(err.message, "bad"); }
});

// ------------------------------------------------------------------ celular: QR e acesso remoto (PC)
let qrTimer = 0;
async function loadRemote() {
  try {
    const st = await link.remote();
    $("#remoteMsg").textContent = st.message;
    $("#remoteBtn").disabled = !st.public_url || st.serving === true;
    $("#remoteBtn").textContent = st.serving ? "Acesso remoto ativo" : "Ativar acesso remoto";
    $("#tsLink").hidden = st.installed;
  } catch (err) { $("#remoteMsg").textContent = err.message; }
}
$("#remoteBtn").addEventListener("click", async () => {
  $("#remoteBtn").disabled = true;
  $("#remoteMsg").textContent = "Ativando e conferindo o endereço…";
  try {
    const st = await link.enableRemote();
    $("#remoteMsg").textContent = st.message;
    toast(st.message, st.serving ? "ok" : "bad");
  } catch (err) { toast(err.message, "bad"); }
  loadRemote();
});
$("#qrBtn").addEventListener("click", makeQr);
async function makeQr() {
  try {
    const p = await link.pairing();
    const box = $("#qrBox");
    if (p.qr_svg) {
      box.innerHTML = p.qr_svg; // SVG gerado pelo próprio núcleo
      $("#qrCode").innerHTML = `Código <b>${esc(p.code)}</b> · vale 5 minutos`;
    } else {
      box.innerHTML = `<p class="muted">Sem endereço para o celular. ${esc((p.remote && p.remote.message) || "")}</p>`;
      $("#qrCode").innerHTML = `Código manual: <b>${esc(p.code)}</b>`;
    }
    clearTimeout(qrTimer);
    qrTimer = setTimeout(() => {
      box.innerHTML = `<button class="btn primary" id="qrBtn2">Gerar novo código</button>`;
      $("#qrCode").textContent = "O código expirou.";
      $("#qrBtn2").addEventListener("click", makeQr);
    }, (p.expires_in || 300) * 1000);
  } catch (err) { toast(err.message, "bad"); }
}

// ------------------------------------------------------------------ ajustes (compartilhados pelo PC)
const settingsNow = () => state.settings || {};
async function saveShared(changes, revert) {
  try { await link.saveSettings(changes); if (MODE === "pc") link.refresh().catch(() => {}); }
  catch (err) { toast(err.message, "bad"); if (revert) revert(); }
}
let nameT = 0;
$("#nameInput").value = prefs.name || "";
$("#nameInput").addEventListener("input", (e) => {
  prefs.name = e.target.value; savePrefs(); renderHello();
  clearTimeout(nameT);
  nameT = setTimeout(() => saveShared({ call_name: e.target.value.trim() }), 600);
});
$("#voiceSelect").addEventListener("change", (e) => saveShared({ voice: e.target.value }));
$("#rateInput").addEventListener("input", (e) => { $("#rateOut").textContent = e.target.value; });
$("#rateInput").addEventListener("change", (e) => saveShared({ rate: Number(e.target.value) }));
$("#voiceTest").addEventListener("click", async () => {
  const text = `Olá, ${name()}. Eu sou a Sexta-Feira.`;
  try {
    const blob = await link.voiceAudio(text, { voice: $("#voiceSelect").value, rate: Number($("#rateInput").value) });
    const url = URL.createObjectURL(blob);
    const a = new Audio(url); a.onended = () => URL.revokeObjectURL(url); await a.play();
  } catch (err) { toast(err.message, "bad"); }
});
$("#ownerInput").addEventListener("change", (e) => {
  const on = e.target.checked;
  saveShared({ only_my_voice: on }, () => { e.target.checked = !on; });
});
$("#strictInput").addEventListener("change", (e) => saveShared({ strictness: e.target.value }));
$("#forgetVoiceBtn").addEventListener("click", async () => {
  const b = $("#forgetVoiceBtn");
  if (b.dataset.armed !== "1") {
    b.dataset.armed = "1"; b.textContent = "Toque de novo para apagar";
    setTimeout(() => { b.dataset.armed = ""; b.textContent = "Apagar gravação"; }, 4000);
    return;
  }
  b.dataset.armed = ""; b.textContent = "Apagar gravação";
  try { await link.forgetVoice(); toast("Gravação da sua voz apagada.", "ok"); } catch (err) { toast(err.message, "bad"); }
});
$("#enrollBtn").addEventListener("click", async () => {
  const app = nativeApp();
  if (MODE === "phone") {
    if (app && typeof app.enrollVoice === "function") { app.enrollVoice(); $("#ownerNote").textContent = "Preparando o microfone…"; }
    return;
  }
  try { const r = await link.enroll(); $("#ownerNote").textContent = r.message; if (!r.ok) toast(r.message, "bad"); }
  catch (err) { toast(err.message, "bad"); }
});
onNative((ev) => { if (ev.type === "enroll" && ev.text) $("#ownerNote").textContent = ev.text; });

let pcVoiceOn = false;
function renderSettings() {
  const st = settingsNow();
  const focus = document.activeElement;
  if (st.call_name !== undefined && focus !== $("#nameInput")) $("#nameInput").value = st.call_name || prefs.name || "";
  renderHello();
  const voices = st.voices || [];
  const sel = $("#voiceSelect");
  if (focus !== sel) {
    sel.innerHTML = `<option value="">Automática (português)</option>` + voices.map((v) =>
      `<option value="${esc(v.name)}">${esc(v.name)}${v.lang ? ` · ${esc(v.lang)}` : ""}</option>`).join("");
    sel.value = st.voice || "";
  }
  $("#voiceBox").hidden = !st.tts;
  $("#voiceNote").textContent = st.tts ? "Vozes instaladas no Windows do PC. O celular toca a mesma voz." : "";
  if (focus !== $("#rateInput")) { $("#rateInput").value = st.rate || 0; $("#rateOut").textContent = String(st.rate || 0); }
  $("#ownerInput").checked = !!st.only_my_voice;
  if (focus !== $("#strictInput")) $("#strictInput").value = st.strictness || "medio";
  const prints = st.prints || [];
  const where = prints.map((p) => p.name).join(" e ");
  if (!$("#ownerNote").dataset.busy) {
    $("#ownerNote").textContent = prints.length ? `Sua voz está gravada (${where}).`
      : "Grave sua voz para a Sexta-Feira só atender você.";
  }
  $("#forgetVoiceBtn").hidden = !prints.length;
  const canEnroll = MODE === "pc" || (nativeApp() && typeof nativeApp().enrollVoice === "function");
  $("#enrollBtn").hidden = !canEnroll;
  $("#enrollBtn").textContent = prints.length ? "Gravar de novo" : "Gravar minha voz";
  // celular: falar com a voz do PC
  if (MODE === "phone" && !!st.tts !== pcVoiceOn) {
    pcVoiceOn = !!st.tts;
    usePcVoice(pcVoiceOn ? (t) => link.voiceAudio(t) : null);
  }
}
$("#motionInput").checked = !!prefs.reduced;
$("#motionInput").addEventListener("change", (e) => {
  prefs.reduced = e.target.checked; savePrefs();
  app.classList.toggle("reduced", prefs.reduced); orb.reduced = reduced();
});
setInterval(() => {
  if (!$(".page[data-page='settings']").classList.contains("active")) return;
  $("#fpsOut").textContent = `${Math.round(orb.fps)} quadros por segundo · ${orb.frameMs.toFixed(2)} ms de trabalho por quadro`;
}, 500);

// ------------------------------------------------------------------ início
renderHello();
setInterval(renderHello, 60000);

function startPc() {
  const hash = readHash();
  let token = hash.token;
  try { if (token) sessionStorage.setItem("sexta.admin", token); else token = sessionStorage.getItem("sexta.admin"); } catch { /* */ }
  clearHash();
  if (!token) { setLine("Abra a Sexta-Feira pelo atalho do programa no PC.", "bad"); orb.setState("offline"); return; }
  link = new PanelLink(token);
  link.on("state", onState).on("voice", onVoice);
  link.on("online", () => { chips(); idleOrb(); });
  link.on("unauthorized", () => setLine("Chave de acesso inválida. Reabra a Sexta-Feira pelo atalho.", "bad"));
  link.open();
  const poll = () => link.refresh().then(() => { const was = restAlive; restAlive = Date.now(); chips(); if (!was && !listening && !['ok', 'bad'].includes(orb.state)) idleOrb(); }).catch(() => { restAlive = 0; chips(); idleOrb(); });
  poll();
  setInterval(() => { if (!link.online) poll(); }, 3000);   // WebSocket fora: consulta periódica
}

function startPhone(creds) {
  $("#pairScreen").hidden = true;
  link = new PhoneLink(creds);
  link.on("state", onState);
  link.on("online", () => { chips(); idleOrb(); });
  link.on("executed", (e) => toast(e.detail, e.ok ? "ok" : "bad"));
  link.on("replaced", () => {
    replacedHere = true;
    setLine("A Sexta-Feira está aberta em outra aba ou janela deste celular. Toque aqui para usar nesta.", "bad");
    orb.setState("offline");
  });
  link.on("unauthorized", () => {
    PhoneLink.forget(); link.close();
    pairScreen(null, "Este celular foi desconectado no PC. Leia um novo QR Code para conectar de novo.");
  });
  link.open();
  setupAssistant(creds);
}

// ------------------------------------------------------------------ app Android: assistente
// Só existe no app (versão 2.1+). O serviço do Android fala direto com o PC por HTTPS com o token deste
// celular, por isso o app recebe as credenciais (ficam só no armazenamento privado do app).
function setupAssistant(creds) {
  const app = nativeApp();
  if (!app || typeof app.assistant !== "function") return;
  try { app.setDevice(JSON.stringify({ token: creds.token, id: creds.device_id || creds.id || "", name: creds.name || "" })); }
  catch { return; }
  const box = $("#assistBox");
  box.hidden = false;
  const paint = (st) => {
    $("#wakeInput").checked = !!st.wake;
    $("#relayInput").checked = !!st.relay;
    if (st.text) $("#assistMsg").textContent = st.text;
  };
  try { paint(JSON.parse(app.assistant())); } catch { /* app antigo */ }
  onNative((ev) => { if (ev.type === "assistant") paint(ev); });
  $("#wakeInput").onchange = (e) => app.setWakeWord(e.target.checked);
  $("#relayInput").onchange = (e) => app.setRelay(e.target.checked);
  $("#wakePcBtn").onclick = () => { $("#assistMsg").textContent = "Mandando o sinal para o PC…"; app.wakePc(); };
}

$("#stateLine").addEventListener("click", () => {
  if (MODE === "phone" && replacedHere && link) { replacedHere = false; link.reopen(); setLine("Conectando…"); }
});

let pairOrb = null;
function pairScreen(code, message) {
  $("#pairScreen").hidden = false;
  pairOrb ||= new Orb($("#pairOrb"), { reduced: reduced() });
  $("#pairName").value = guessPhoneName();
  phoneModel().then((m) => { if (m && $("#pairName").value === guessPhoneName()) $("#pairName").value = guessPhoneName(navigator.userAgent, m); });
  if (message) $("#pairMsg").textContent = message;
  const canPair = !!code;
  $("#pairName").closest(".field").hidden = !canPair;
  $("#pairBtn").hidden = !canPair;
  if (!canPair && !message) $("#pairMsg").textContent = "No PC, abra a Sexta-Feira → Celular → Gerar código e leia o QR com a câmera.";
  if (!canPair && nativeApp()) {   // no app: o botão abre o leitor de QR do Android
    $("#pairBtn").hidden = false;
    $("#pairBtn").textContent = "Ler QR Code do PC";
    $("#pairBtn").onclick = () => nativeApp().scan();
    return;
  }
  $("#pairBtn").textContent = "Conectar";
  $("#pairBtn").onclick = async () => {
    $("#pairBtn").disabled = true;
    try {
      if (nativeApp()) nativeApp().askNotifications();
      else if ("Notification" in window && Notification.permission === "default") await Notification.requestPermission();
      const creds = await PhoneLink.pair(code, $("#pairName").value.trim() || guessPhoneName());
      toast("Celular conectado à Sexta-Feira.", "ok");
      startPhone(creds);
    } catch (err) { $("#pairMsg").textContent = err.message; pairOrb.setState("bad"); }
    $("#pairBtn").disabled = false;
  };
}

if (MODE === "phone") {
  if ("serviceWorker" in navigator && window.isSecureContext) navigator.serviceWorker.register("sw.js").catch(() => {});
  const hash = readHash();
  clearHash();
  const saved = PhoneLink.saved();
  if (hash.pair) pairScreen(hash.pair);
  else if (saved) startPhone(saved);
  else pairScreen(null);
  // O leitor de QR do app abre /m/#pair=… na mesma página: só o "#" muda e a página não recarrega.
  window.addEventListener("hashchange", () => {
    const h = readHash();
    if (!h.pair) return;
    clearHash();
    if (link) { link.close(); link = null; }
    pairScreen(h.pair);
  });
  onNative((ev) => { if (ev.type === "notify-permission") toast(ev.ok ? "Notificações permitidas." : "Notificações bloqueadas nas configurações do celular.", ev.ok ? "ok" : "bad"); });
  $("#notifyBtn").addEventListener("click", async () => {
    if (nativeApp()) { nativeApp().askNotifications(); return; }
    if (!("Notification" in window)) { toast("Este navegador não mostra notificações.", "bad"); return; }
    const r = await Notification.requestPermission();
    toast(r === "granted" ? "Notificações permitidas." : "Notificações bloqueadas nas configurações do celular.", r === "granted" ? "ok" : "bad");
  });
  $("#forgetBtn").addEventListener("click", () => {
    PhoneLink.forget(); if (link) link.close();
    if (nativeApp()) { nativeApp().forget(); return; }   // volta para a tela de ler QR do app
    pairScreen(null, "Celular desconectado. Para remover de vez, apague-o também no PC.");
  });
} else {
  startPc();
}
app.removeAttribute("data-boot");


// ================================================================== painel (2.3): widgets, funções, música
const ICON = {
  mic: '<svg viewBox="0 0 24 24"><rect x="9" y="3" width="6" height="11" rx="3"/><path d="M5 11a7 7 0 0 0 14 0M12 18v3"/></svg>',
  user: '<svg viewBox="0 0 24 24"><circle cx="12" cy="8" r="4"/><path d="M4 21a8 8 0 0 1 16 0"/></svg>',
  phone: '<svg viewBox="0 0 24 24"><rect x="7" y="3" width="10" height="18" rx="2"/><path d="M11 18h2"/></svg>',
  globe: '<svg viewBox="0 0 24 24"><circle cx="12" cy="12" r="9"/><path d="M3 12h18M12 3a14 14 0 0 1 0 18M12 3a14 14 0 0 0 0 18"/></svg>',
  pc: '<svg viewBox="0 0 24 24"><rect x="4" y="4" width="16" height="12" rx="2"/><path d="M8 20h8M12 16v4"/></svg>',
  brain: '<svg viewBox="0 0 24 24"><path d="M9 4a3 3 0 0 0-3 3 3 3 0 0 0-2 5 3 3 0 0 0 2 5 3 3 0 0 0 6 1V5a2 2 0 0 0-3-1zM15 4a3 3 0 0 1 3 3 3 3 0 0 1 2 5 3 3 0 0 1-2 5 3 3 0 0 1-6 1"/></svg>',
  bell: '<svg viewBox="0 0 24 24"><path d="M6 16V11a6 6 0 0 1 12 0v5l2 2H4z"/><path d="M10 20a2 2 0 0 0 4 0"/></svg>',
};

const FUNCTIONS = [
  ["▶️", "YouTube", ["abre um vídeo do Cariani no YouTube", "pesquisa receita de pão no YouTube"]],
  ["🎵", "Música", ["toca Linkin Park", "próxima", "pausa", "toca Chase Atlantic no Spotify"]],
  ["🔊", "Volume", ["aumenta o som", "volume em 40", "silencia o PC"]],
  ["⏱️", "Timers e foco", ["timer de 10 minutos para a pizza", "modo foco", "cancela os timers"]],
  ["⏰", "Lembretes", ["me lembra de ligar pro cliente em 30 minutos", "me lembra de tomar água às 15h"]],
  ["📝", "Notas", ["anota que a reunião é sexta", "mostra minhas notas"]],
  ["🌦️", "Clima", ["vai chover hoje?", "como está o clima em Curitiba", "clima amanhã"]],
  ["💵", "Cotações", ["quanto está o dólar", "cotação do bitcoin", "quanto está o euro"]],
  ["🕒", "Datas", ["que horas são", "que dia é hoje", "quantos dias faltam pro Natal"]],
  ["💻", "PC", ["como está meu PC?", "bloqueia o PC", "suspende o computador", "desliga o PC"]],
  ["🪟", "Janelas e apps", ["abre o Spotify", "fecha o Chrome", "minimiza tudo", "fecha todas as janelas"]],
  ["🌐", "Sites e pesquisa", ["abre o YouTube", "abre o Gmail", "pesquisa bolo de cenoura"]],
  ["📁", "Arquivos e projetos", ["procura arquivos do relatório", "abre meu projeto"]],
  ["🔐", "Senhas e textos", ["gera uma senha de 20", "copia meu pix"]],
  ["🎲", "Sorteios e jogos", ["cara ou coroa", "joga um dado", "sorteia um número de 1 a 50", "pedra"]],
  ["😄", "Diversão", ["conta uma piada", "me conta uma curiosidade"]],
  ["📣", "Avisos e fala", ["avisa no celular que o almoço está pronto", "fala bom dia no computador"]],
  ["⚡", "Ligar o PC", ["ligue o computador (pelo celular)"]],
];
const SEARCH = [
  ...Object.entries(TITLES).map(([page, label]) => ({ label, hint: "Página", page })),
  { label: "Voz da Sexta-Feira", hint: "Voz", page: "voice" }, { label: "Só a minha voz", hint: "Voz", page: "voice" },
  { label: "Gravar minha voz", hint: "Voz", page: "voice" }, { label: "Onde tocar música", hint: "Música", page: "music" },
  { label: "Ensinar a abrir", hint: "Funções", page: "functions" }, { label: "Textos rápidos", hint: "Funções", page: "functions" },
  { label: "Beber água / pausas", hint: "Funções", page: "functions" }, { label: "Cidade do clima", hint: "Ajustes", page: "settings" },
  { label: "Conectar celular (QR Code)", hint: "Celular", page: "phone" }, { label: "Acesso remoto (Tailscale)", hint: "Celular", page: "phone" },
  { label: "Como devo te chamar", hint: "Ajustes", page: "settings" }, { label: "Animações reduzidas", hint: "Ajustes", page: "settings" },
  ...FUNCTIONS.map(([, label, ex]) => ({ label, hint: `diga: ${ex[0]}`, page: "functions" })),
];
const PROVIDERS = [
  ["youtube_music", "YouTube Music", "Já abre tocando a música."],
  ["spotify", "Spotify", "Procura no Spotify (app ou site)."],
  ["youtube", "YouTube", "Abre o clipe tocando."],
  ["deezer", "Deezer", "Procura no Deezer."],
  ["browser", "Pesquisar no navegador", "Pesquisa a música no Google."],
];

// ---- falar / pedir por um botão
function sayIt(text) {
  if (text === "__talk") { $("#micBtn").click(); return; }
  submit(text, "auto");
}
document.addEventListener("click", (e) => {
  const b = e.target.closest("[data-say]");
  if (b) sayIt(b.dataset.say);
});
$("#talkBtn").addEventListener("click", () => $("#micBtn").click());
$("#playForm").addEventListener("submit", (e) => {
  e.preventDefault();
  const q = $("#playInput").value.trim();
  if (q) { submit("toca " + q, "auto"); $("#playInput").value = ""; }
});

// ---- status, prontidão e widgets
function readiness() {
  const st = state.settings || {};
  const devs = state.devices || [];
  const pc = devs.find((d) => d.kind === "windows");
  const phones = devs.filter((d) => d.kind === "android");
  const items = [
    { key: "pc", ic: ICON.pc, title: "PC conectado", on: !!(pc && pc.online), ok: "Pronto para executar", no: "O agente do PC está fora", go: "devices" },
    { key: "voice", ic: ICON.mic, title: "Voz", on: !!st.tts, ok: st.voice || "Voz automática", no: "Escolha uma voz", go: "voice" },
    { key: "owner", ic: ICON.user, title: "Só a minha voz", on: !!(st.prints || []).length, ok: st.only_my_voice ? "Ligado" : "Voz gravada", no: "Grave sua voz", go: "voice" },
    { key: "phone", ic: ICON.phone, title: "Celulares", on: phones.length > 0, ok: `${phones.length} conectado(s)`, no: "Conecte pelo QR Code", go: MODE === "pc" ? "phone" : "devices" },
    { key: "brain", ic: ICON.brain, title: "Cérebro (IA)", on: !!(state.ai && state.ai.online), ok: "IA local respondendo", no: "Só comandos diretos", go: "settings" },
    { key: "remind", ic: ICON.bell, title: "Lembretes", on: true, ok: `${(st.reminders || []).length} agendado(s)`, no: "", go: "functions" },
  ];
  return items;
}

function renderDash() {
  const items = readiness();
  const done = items.filter((x) => x.on).length;
  const pct = Math.round((100 * done) / items.length);
  $("#readyPct").textContent = pct + "%";
  $("#readyArc").style.setProperty("stroke-dashoffset", String(169.6 * (1 - pct / 100)));
  $("#ready").classList.toggle("full", pct === 100);
  const todo = items.find((x) => !x.on);
  const banner = $("#readyBanner");
  banner.classList.toggle("todo", !!todo);
  banner.innerHTML = todo
    ? `<span>⚠️</span><span><b>Falta pouco.</b> ${esc(todo.title)}: ${esc(todo.no)}.</span><button class="btn small" data-goto2="${todo.go}">Resolver</button>`
    : `<span>✅</span><span><b>Tudo configurado!</b> A Sexta-Feira está 100% pronta.</span>`;
  const grid = $("#statusGrid");
  const html = items.map((x) => `<button class="st-card ${x.on ? "on" : "off"}" data-goto2="${x.go}">
      <span class="ic">${x.ic}</span><b>${esc(x.title)}</b><small>${esc(x.on ? x.ok : x.no)}</small></button>`).join("");
  if (grid.dataset.html !== html) { grid.innerHTML = html; grid.dataset.html = html; }
  renderReminders(); renderMeters(); renderFunctionsData(); renderProviders();
  $("#musicWhere").textContent = (PROVIDERS.find((p) => p[0] === (state.settings || {}).music_provider) || PROVIDERS[0])[1];
  const city = (state.settings || {}).city || "São Paulo";
  if (document.activeElement !== $("#cityInput")) $("#cityInput").value = city;
  if (city !== weatherCity) loadWeather();
}
document.addEventListener("click", (e) => {
  const b = e.target.closest("[data-goto2]");
  if (b) show(b.dataset.goto2);
});

const TRY = ["toca Linkin Park", "timer de 10 minutos", "como está meu PC?", "vai chover hoje?", "quanto está o dólar",
  "me lembra de beber água em 30 minutos", "abre o YouTube", "conta uma piada", "quantos dias faltam pro Natal", "volume em 30"];
$("#tryChips").innerHTML = TRY.map((t) => `<button class="say" data-say="${esc(t)}">“${esc(t)}”</button>`).join("");

function hhmm(ts) { const d = new Date(ts * 1000); return `${d.getHours()}h${String(d.getMinutes()).padStart(2, "0")}`; }
function renderReminders() {
  const st = state.settings || {};
  const rem = (st.reminders || []).slice(0, 4).map((r) =>
    `<li><span>${esc(r.kind === "timer" ? (r.text === "Timer" ? "Timer" : r.text) : r.text)}</span><time>${hhmm(r.due)}</time></li>`);
  const notes = (st.notes || []).slice(0, 3).map((n) => `<li class="note"><span>${esc(n.text)}</span></li>`);
  const html = rem.concat(notes).join("") || `<li class="note"><span class="muted">Nada por aqui. Diga “me lembra de…” ou “anota que…”.</span></li>`;
  if ($("#reminders").innerHTML !== html) $("#reminders").innerHTML = html;
}

function meter(label, value, text) {
  const tone = value >= 90 ? "bad" : value >= 75 ? "warn" : "";
  return `<div class="meter ${tone}"><div class="lbl"><span>${label}</span><b>${text}</b></div>
    <div class="bar-bg"><div class="bar-fg" data-v="${Math.max(0, Math.min(100, value)) / 100}"></div></div></div>`;
}
function renderMeters() {
  const stats = Object.values(state.stats || {})[0];
  const box = $("#meters");
  if (!stats) { if (!box.querySelector(".muted")) box.innerHTML = `<p class="muted">Aguardando o PC…</p>`; return; }
  const key = [stats.cpu, stats.mem, stats.disk, stats.battery].join("|");
  if (box.dataset.key === key) return;
  box.dataset.key = key;
  box.innerHTML = meter("Processador", stats.cpu, `${Math.round(stats.cpu)}%`)
    + meter("Memória", stats.mem, `${stats.mem_used_gb ?? "?"} de ${stats.mem_total_gb ?? "?"} GB`)
    + (stats.disk != null ? meter("Disco", stats.disk, `${Math.round(stats.disk)}%`) : "")
    + (stats.battery != null ? meter("Bateria", 100 - stats.battery, `${Math.round(stats.battery)}%`) : "");
  requestAnimationFrame(() => $$(".bar-fg", box).forEach((b) => b.style.setProperty("transform", `scaleX(${b.dataset.v})`)));
}

const SKY_ICON = (code) => (code === 0 || code === 1 ? "☀️" : code <= 3 ? "⛅" : code <= 48 ? "🌫️" : code <= 67 || (code >= 80 && code <= 82) ? "🌧️" : code >= 95 ? "⛈️" : "🌥️");
let weatherCity = null;
let weatherAt = 0;
async function loadWeather(force = false) {
  const city = (state.settings || {}).city || "São Paulo";
  if (!link || (!force && city === weatherCity && Date.now() - weatherAt < 15 * 60e3)) return;
  weatherCity = city; weatherAt = Date.now();
  $("#weatherCity").textContent = city;
  try {
    const w = await link.api("GET", "/api/widgets/weather");
    $("#weatherCity").textContent = w.city;
    $("#weatherBody").innerHTML = `<span class="temp">${SKY_ICON(w.code)} ${w.temp}°</span>
      <span class="sky">${esc(w.sky)}</span>
      <span class="mm">Máx ${w.days[0].max}° · Mín ${w.days[0].min}° · chuva ${w.days[0].rain}%</span>`;
  } catch (err) {
    $("#weatherBody").innerHTML = `<p class="muted">${esc(err.message)}</p>`;
    weatherAt = Date.now() - 14 * 60e3;   // tenta de novo em ~1 minuto
  }
}
setInterval(() => loadWeather(), 60e3);

// ---- funções: catálogo, ensinar a abrir, textos rápidos, bem-estar
$("#fnGrid").innerHTML = FUNCTIONS.map(([ic, title, ex]) => `<article class="fn"><h3><i>${ic}</i>${esc(title)}</h3>
  <div class="ex">${ex.map((t) => `<button class="say" data-say="${esc(t.replace(/ \(.*\)$/, ""))}">“${esc(t)}”</button>`).join("")}</div></article>`).join("");

function renderFunctionsData() {
  const st = state.settings || {};
  const sc = Object.entries(st.shortcuts || {});
  const teach = sc.map(([k, v]) => `<li><b>${esc(v.label || k)}</b><span>${esc(v.kind === "folder" ? "📁 " : "🌐 ")}${esc(v.target)}</span>
      <button class="btn small danger" data-del-short="${esc(k)}">Remover</button></li>`).join("") || `<li><span>Nada ensinado ainda.</span></li>`;
  if ($("#teachList").innerHTML !== teach) $("#teachList").innerHTML = teach;
  const sn = Object.entries(st.snippets || {});
  const snip = sn.map(([k, v]) => `<li><b>${esc(k)}</b><span>${esc(v.length > 3 ? v.slice(0, 3) + "•••" : "•••")}</span>
      <button class="btn small danger" data-del-snip="${esc(k)}">Remover</button></li>`).join("") || `<li><span>Nenhum texto guardado.</span></li>`;
  if ($("#snipList").innerHTML !== snip) $("#snipList").innerHTML = snip;
  if (document.activeElement !== $("#waterEvery")) $("#waterEvery").value = String(st.water_every || 0);
  if (document.activeElement !== $("#stretchEvery")) $("#stretchEvery").value = String(st.stretch_every || 0);
}
$("#teachKind").addEventListener("change", (e) => {
  $("#teachTarget").placeholder = e.target.value === "folder" ? "Pasta (ex.: D:\\Projetos)" : "Endereço (ex.: meusite.com.br)";
});
$("#teachForm").addEventListener("submit", async (e) => {
  e.preventDefault();
  const name = $("#teachName").value.trim();
  const sc = { ...((state.settings || {}).shortcuts || {}) };
  sc[name] = { kind: $("#teachKind").value, target: $("#teachTarget").value.trim(), label: name };
  try {
    await link.saveSettings({ shortcuts: sc });
    toast(`Pronto! Diga “abre ${name}”.`, "ok");
    $("#teachName").value = ""; $("#teachTarget").value = "";
    if (MODE === "pc") link.refresh().catch(() => {});
  } catch (err) { toast(err.message, "bad"); }
});
$("#snipForm").addEventListener("submit", async (e) => {
  e.preventDefault();
  const name = $("#snipName").value.trim();
  const sn = { ...((state.settings || {}).snippets || {}) };
  sn[name] = $("#snipText").value;
  try {
    await link.saveSettings({ snippets: sn });
    toast(`Guardado. Diga “copia meu ${name}”.`, "ok");
    $("#snipName").value = ""; $("#snipText").value = "";
    if (MODE === "pc") link.refresh().catch(() => {});
  } catch (err) { toast(err.message, "bad"); }
});
document.addEventListener("click", async (e) => {
  const a = e.target.closest("[data-del-short]");
  const b = e.target.closest("[data-del-snip]");
  if (!a && !b) return;
  const st = state.settings || {};
  const change = a ? { shortcuts: { ...(st.shortcuts || {}) } } : { snippets: { ...(st.snippets || {}) } };
  delete (a ? change.shortcuts : change.snippets)[a ? a.dataset.delShort : b.dataset.delSnip];
  try { await link.saveSettings(change); if (MODE === "pc") link.refresh().catch(() => {}); } catch (err) { toast(err.message, "bad"); }
});
for (const [id, key] of [["#waterEvery", "water_every"], ["#stretchEvery", "stretch_every"]]) {
  $(id).addEventListener("change", (e) => saveShared({ [key]: Number(e.target.value) }));
}
let cityT = 0;
$("#cityInput").addEventListener("input", (e) => {
  clearTimeout(cityT);
  cityT = setTimeout(() => e.target.value.trim() && saveShared({ city: e.target.value.trim() }), 800);
});

// ---- música
function renderProviders() {
  const cur = (state.settings || {}).music_provider || "youtube_music";
  const html = PROVIDERS.map(([id, title, sub]) => `<button class="prov" data-prov="${id}" aria-pressed="${id === cur}">
    <b>${esc(title)}</b><small>${esc(sub)}</small></button>`).join("");
  if ($("#providers").innerHTML !== html) $("#providers").innerHTML = html;
}
$("#providers").addEventListener("click", (e) => {
  const b = e.target.closest("[data-prov]");
  if (b) saveShared({ music_provider: b.dataset.prov });
});

// ---- busca (Ctrl K)
let searchSel = 0;
function searchRender() {
  const q = $("#searchInput").value.trim().toLowerCase().normalize("NFD").replace(/\p{M}/gu, "");
  const box = $("#searchResults");
  if (!q) { box.hidden = true; return; }
  const hits = SEARCH.filter((x) => (x.label + " " + x.hint).toLowerCase().normalize("NFD").replace(/\p{M}/gu, "").includes(q)).slice(0, 8);
  hits.push({ label: `Pedir: “${$("#searchInput").value.trim()}”`, hint: "Enviar", say: $("#searchInput").value.trim() });
  searchSel = Math.min(searchSel, hits.length - 1);
  box.innerHTML = hits.map((h, i) => `<li role="option" data-i="${i}" aria-selected="${i === searchSel}">${esc(h.label)}<small>${esc(h.hint)}</small></li>`).join("");
  box.hidden = false;
  box._hits = hits;
}
function searchGo(i) {
  const h = ($("#searchResults")._hits || [])[i];
  if (!h) return;
  if (h.say) submit(h.say, "auto"); else show(h.page);
  $("#searchInput").value = ""; $("#searchResults").hidden = true; $("#searchInput").blur();
}
$("#searchInput").addEventListener("input", () => { searchSel = 0; searchRender(); });
$("#searchInput").addEventListener("keydown", (e) => {
  const n = ($("#searchResults")._hits || []).length;
  if (e.key === "ArrowDown") { searchSel = (searchSel + 1) % Math.max(n, 1); searchRender(); e.preventDefault(); }
  else if (e.key === "ArrowUp") { searchSel = (searchSel - 1 + n) % Math.max(n, 1); searchRender(); e.preventDefault(); }
  else if (e.key === "Enter") { searchGo(searchSel); e.preventDefault(); }
  else if (e.key === "Escape") { $("#searchResults").hidden = true; e.target.blur(); }
});
$("#searchResults").addEventListener("mousedown", (e) => {
  const li = e.target.closest("li");
  if (li) { e.preventDefault(); searchGo(Number(li.dataset.i)); }
});
$("#searchInput").addEventListener("blur", () => setTimeout(() => { $("#searchResults").hidden = true; }, 120));
addEventListener("keydown", (e) => {
  if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k") { e.preventDefault(); $("#searchInput").focus(); }
});


// ---- microfone do PC (escolher e testar)
async function loadMics() {
  if (MODE !== "pc" || !link) return;
  try {
    const { mics } = await link.api("GET", "/api/voice/mics");
    const cur = (state.settings || {}).pc_mic || "";
    $("#micSelect").innerHTML = `<option value="">Padrão do Windows</option>` +
      mics.map((m) => `<option value="${esc(m)}">${esc(m)}</option>`).join("");
    $("#micSelect").value = mics.includes(cur) ? cur : "";
  } catch { /* sem lista: fica o padrão */ }
}
$$(".nav[data-page='voice']").forEach((b) => b.addEventListener("click", loadMics));
$("#micSelect").addEventListener("change", async (e) => {
  await saveShared({ pc_mic: e.target.value });
  if (listening) { try { await link.mic(false); await link.mic(true); } catch { /* segue */ } }
  $("#micNote").textContent = "Microfone trocado. Toque em Testar e fale alguma coisa.";
});
$("#micTest").addEventListener("click", async () => {
  $("#micNote").textContent = "Fale alguma coisa por uns segundos… (o que eu ouvir aparece no Início)";
  try {
    const r = await link.mic(true);
    if (!r.listening) $("#micNote").textContent = r.message || "Não consegui ligar o microfone.";
  } catch (err) { $("#micNote").textContent = err.message; }
});
