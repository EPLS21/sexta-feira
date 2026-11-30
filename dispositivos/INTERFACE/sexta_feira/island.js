// Ilha dinâmica: pílula no topo da tela que se expande com o que está acontecendo.
// O programa do PC (Qt) lê o título da página ("island:LxA") e ajusta a janela transparente a esse tamanho.
import { PanelLink, STATUS, readHash, clearHash } from "./core.js";

const $ = (s) => document.querySelector(s);
const island = $("#island");
const SIZES = { idle: [200, 38], listening: [420, 52], message: [440, 64], confirm: [480, 72], panel: [440, 150] };
const PAD_W = 36, PAD_H = 34;            // espaço para a sombra e a margem superior
let view = "idle";
let shrinkT = 0, msgT = 0;
let hover = false, listening = false;
let pendingConfirm = null;
let state = { devices: [], commands: [] };
const known = new Map();
const online = new Map();
let first = true;

function windowSize(v) { const [w, h] = SIZES[v]; return `island:${w + PAD_W}x${h + PAD_H}`; }

function setView(v) {
  if (v === view) return;
  const grow = SIZES[v][0] * SIZES[v][1] > SIZES[view][0] * SIZES[view][1];
  clearTimeout(shrinkT);
  if (grow) document.title = windowSize(v);            // aumenta a janela antes de crescer
  else shrinkT = setTimeout(() => { if (view === v) document.title = windowSize(v); }, 520);  // diminui depois
  view = v;
  island.dataset.view = v;
}

function settle() {
  if (pendingConfirm) return setView("confirm");
  if (listening) return setView("listening");
  if (hover) { renderPanel(); return setView("panel"); }
  setView("idle");
}

function message(title, detail = "", tone = "", badge = "•") {
  $("#msgTitle").textContent = title;
  $("#msgDetail").textContent = detail;
  const b = $("#msgBadge");
  b.className = "badge " + tone;
  b.textContent = badge;
  if (pendingConfirm || listening) return;            // não esconde o que é mais importante
  setView("message");
  clearTimeout(msgT);
  msgT = setTimeout(settle, 4200);
}

function tick() {
  const now = new Date();
  const hm = now.toLocaleTimeString("pt-BR", { hour: "2-digit", minute: "2-digit" });
  $("#time").textContent = hm;
  $("#bigTime").textContent = hm;
  $("#bigDate").textContent = now.toLocaleDateString("pt-BR", { weekday: "long", day: "numeric", month: "long" });
}

function renderPanel() {
  $("#plist").innerHTML = "";
  for (const d of state.devices || []) {
    const li = document.createElement("li");
    const dot = document.createElement("i");
    if (d.online) dot.className = "on";
    li.append(dot, document.createTextNode(d.name));
    $("#plist").append(li);
  }
}

function onState(s) {
  state = s;
  const devs = s.devices || [];
  $("#devs").textContent = devs.length ? `${devs.filter((d) => d.online).length}/${devs.length} online` : "";
  for (const d of devs) {
    const was = online.get(d.id);
    if (!first && was !== undefined && was !== d.online) {
      message(d.online ? `${d.name} conectou` : `${d.name} desconectou`, "", d.online ? "ok" : "bad", d.online ? "✓" : "!");
    }
    online.set(d.id, d.online);
  }
  for (const c of s.commands || []) {
    const before = known.get(c.id);
    if (!first && before !== c.status) {
      if (c.status === "pending_confirmation") {
        pendingConfirm = c;
        $("#cfTitle").textContent = `Confirmar: ${c.summary}`;
        $("#cfDetail").textContent = c.target_name ? `em ${c.target_name} · pedido “${c.text}”` : `pedido “${c.text}”`;
      } else if (c.status === "done") message(c.summary, (c.result && c.result.detail) || "", "ok", "✓");
      else if (["failed", "rejected", "lost", "expired"].includes(c.status)) {
        message(`${STATUS[c.status]}: ${c.summary !== "—" ? c.summary : c.text}`, (c.result && c.result.detail) || "", "bad", "!");
      }
    }
    known.set(c.id, c.status);
  }
  if (pendingConfirm && !(s.commands || []).some((c) => c.id === pendingConfirm.id && c.status === "pending_confirmation")) {
    pendingConfirm = null;
  }
  first = false;
  if (view === "panel") renderPanel();
  if (view !== "message" || pendingConfirm || listening) settle();   // confirmação passa na frente
}

function onVoice(m) {
  if (m.kind === "listening" || m.kind === "armed") { listening = true; $("#listenText").textContent = m.kind === "armed" ? "Pode falar…" : "Ouvindo…"; }
  else if (m.kind === "partial") { listening = true; $("#listenText").textContent = m.text; }
  else if (m.kind === "command") { listening = false; message(`“${m.text}”`, "Entendendo o pedido…", "", "…"); return; }
  else if (m.kind === "error") { listening = false; message("Microfone", m.text, "bad", "!"); return; }
  else if (m.kind === "stopped" || m.kind === "cancelled") listening = false;
  settle();
}

island.addEventListener("mouseenter", () => { hover = true; if (view === "idle") settle(); });
island.addEventListener("mouseleave", () => { hover = false; if (view === "panel") settle(); });

let link = null;
async function decide(approve) {
  if (!pendingConfirm || !link) return;
  const id = pendingConfirm.id;
  pendingConfirm = null;
  try { await link.decide(id, approve); message(approve ? "Confirmado" : "Recusado", "", approve ? "ok" : "", approve ? "✓" : "×"); }
  catch (e) { message("Não deu certo", e.message, "bad", "!"); }
}
$("#cfYes").addEventListener("click", () => decide(true));
$("#cfNo").addEventListener("click", () => decide(false));

tick();
setInterval(tick, 1000);
document.title = windowSize("idle");
window.island = { setView, message, onState, onVoice };    // usado pelos testes

const hash = readHash();
let token = hash.token;
try { if (token) sessionStorage.setItem("sexta.admin", token); else token = sessionStorage.getItem("sexta.admin"); } catch { /* */ }
clearHash();
if (token) {
  link = new PanelLink(token);
  link.on("state", onState).on("voice", onVoice);
  link.on("online", (on) => $(".pulse").classList.toggle("off", !on));
  link.open();
  let alive = 0;
  const poll = () => link.refresh().then(() => { alive = Date.now(); $(".pulse").classList.remove("off"); })
    .catch(() => { if (!link.online) $(".pulse").classList.add("off"); });
  poll();
  setInterval(() => { if (!link.online && Date.now() - alive > 2500) poll(); }, 3000);
}
