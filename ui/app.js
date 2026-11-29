// Sexta-feira — lógica da interface. Conversa com o núcleo Python por WebSocket.
const $ = s => document.querySelector(s);
const $$ = s => [...document.querySelectorAll(s)];
const api = window.sexta || { expandir() {}, imersivo() {}, notificar() {}, aoExpandir() {}, telaCheia() {} };
const IMERSIVO = new URLSearchParams(location.search).get('modo') === 'imersivo';
if (IMERSIVO) document.body.classList.add('modo-imersivo');

const st = { estado: 'repouso', nivel: 0, config: {}, painel: {}, memoria: [], conectado: false };
const ESTADOS = {
  repouso: { txt: 'Sexta-feira', cor: [79, 227, 255] },
  ouvindo: { txt: 'Ouvindo…', cor: [77, 255, 166] },
  pensando: { txt: 'Pensando…', cor: [255, 194, 77] },
  falando: { txt: 'Falando', cor: [79, 227, 255] },
  offline: { txt: 'Conectando…', cor: [120, 140, 150] },
};

// ---------- WebSocket ----------
let ws;
function conectar() {
  ws = new WebSocket('ws://127.0.0.1:8765');
  ws.onopen = () => { st.conectado = true; setEstado('repouso'); };
  ws.onclose = () => { st.conectado = false; setEstado('offline'); setTimeout(conectar, 1500); };
  ws.onmessage = ev => tratar(JSON.parse(ev.data));
}
const enviar = obj => ws && ws.readyState === 1 && ws.send(JSON.stringify(obj));

function tratar(m) {
  switch (m.evento) {
    case 'inicio':
      st.config = m.config; st.memoria = m.memoria; Object.assign(st.painel, m.painel);
      preencherAjustes(m); renderPainel(); renderMemoria(); break;
    case 'estado': setEstado(m.estado); break;
    case 'usuario': $('#ultimo-usuario').textContent = m.texto; break;
    case 'resposta': $('#ultima-resposta').textContent = m.texto; $('#im-fala').textContent = m.texto; break;
    case 'nivel_voz': case 'nivel_mic': st.nivel = Math.min(1, m.nivel); break;
    case 'painel': Object.assign(st.painel, m); renderPainel(); break;
    case 'notificacao': api.notificar(m.titulo, m.texto); break;
    case 'tela_cheia': api.telaCheia(m.ativo); break;
    case 'erro': $('#ultima-resposta').textContent = '⚠ ' + m.texto; break;
  }
}

function setEstado(e) {
  st.estado = e;
  $('#estado-txt').textContent = (ESTADOS[e] || ESTADOS.repouso).txt;
}

// ---------- Orbe (estilo reator) ----------
function desenharOrbe(cv, t) {
  const c = cv.getContext('2d'), W = cv.width, H = cv.height, cx = W / 2, cy = H / 2, R = W * 0.42;
  const [r, g, b] = (ESTADOS[st.estado] || ESTADOS.repouso).cor;
  const cor = a => `rgba(${r},${g},${b},${a})`;
  const pulso = st.estado === 'pensando' ? 0.5 + 0.5 * Math.sin(t / 180) : st.nivel;
  c.clearRect(0, 0, W, H);
  // brilho
  const grad = c.createRadialGradient(cx, cy, 0, cx, cy, R);
  grad.addColorStop(0, cor(0.55 + 0.4 * pulso)); grad.addColorStop(0.35, cor(0.18)); grad.addColorStop(1, cor(0));
  c.fillStyle = grad; c.beginPath(); c.arc(cx, cy, R, 0, Math.PI * 2); c.fill();
  // núcleo
  c.fillStyle = cor(0.9); c.beginPath(); c.arc(cx, cy, R * (0.16 + 0.08 * pulso), 0, Math.PI * 2); c.fill();
  // anéis girando
  c.lineCap = 'round';
  const aneis = [[0.38, 1, 3, 0.9], [0.56, -0.6, 5, 0.6], [0.74, 0.35, 8, 0.4], [0.9, -0.2, 2, 0.25]];
  for (const [fr, vel, seg, alfa] of aneis) {
    const rr = R * fr * (1 + 0.06 * pulso), giro = t / 1000 * vel * (st.estado === 'ouvindo' ? 2.4 : 1);
    c.strokeStyle = cor(alfa); c.lineWidth = Math.max(1, W / 110);
    for (let i = 0; i < seg; i++) {
      const a0 = giro + (i / seg) * Math.PI * 2;
      c.beginPath(); c.arc(cx, cy, rr, a0, a0 + (Math.PI * 2 / seg) * 0.62); c.stroke();
    }
  }
  // onda de voz
  if (st.estado === 'falando' || st.estado === 'ouvindo') {
    c.strokeStyle = cor(0.8); c.lineWidth = Math.max(1, W / 160); c.beginPath();
    for (let i = 0; i <= 120; i++) {
      const a = (i / 120) * Math.PI * 2;
      const rr = R * 0.3 + Math.sin(a * 6 + t / 90) * R * 0.08 * st.nivel + Math.sin(a * 11 - t / 70) * R * 0.04 * st.nivel;
      const x = cx + Math.cos(a) * rr, y = cy + Math.sin(a) * rr;
      i ? c.lineTo(x, y) : c.moveTo(x, y);
    }
    c.stroke();
  }
}
function animar(t) {
  st.nivel *= 0.92;
  for (const id of ['#orb-mini', '#orb', '#orb-grande']) { const cv = $(id); if (cv && cv.offsetParent !== null) desenharOrbe(cv, t); }
  requestAnimationFrame(animar);
}

// ---------- Painel ----------
const fmtTempo = s => { s = Math.max(0, Math.round(s)); const h = Math.floor(s / 3600), m = Math.floor(s % 3600 / 60), x = s % 60;
  return (h ? h + ':' + String(m).padStart(2, '0') : m) + ':' + String(x).padStart(2, '0'); };
const el = (tag, cls, txt) => { const e = document.createElement(tag); if (cls) e.className = cls; if (txt != null) e.textContent = txt; return e; };

function renderPainel() {
  const p = st.painel;
  // água
  if (p.agua) $('#agua-mini').textContent = `💧 ${p.agua.copos}/${p.agua.meta}`;
  // lembretes
  const L = $('#lista-lembretes'); L.replaceChildren();
  (p.lembretes || []).sort((a, b) => a.quando - b.quando).slice(0, 5).forEach(l => {
    const d = new Date(l.quando * 1000), it = el('div', 'item');
    it.append(el('span', 'meta', d.toLocaleString('pt-BR', { weekday: 'short', hour: '2-digit', minute: '2-digit' })),
      el('span', 'txt', (l.alarme ? '⏰ ' : '🔔 ') + l.texto));
    L.append(it);
  });
  // tarefas
  const T = $('#lista-tarefas'); T.replaceChildren();
  (p.tarefas || []).forEach(t => {
    const it = el('div', 'item' + (t.feita ? ' feita' : '')), cb = el('input');
    cb.type = 'checkbox'; cb.checked = t.feita; cb.onchange = () => enviar({ tipo: 'concluir_tarefa', id: t.id });
    const x = el('button', 'x', '✕'); x.onclick = () => enviar({ tipo: 'apagar_tarefa', id: t.id });
    it.append(cb, el('span', 'txt', (t.prioridade === 'alta' ? '❗ ' : '') + t.texto), el('span', 'meta', t.lista !== 'geral' ? t.lista : ''), x);
    T.append(it);
  });
  // notas e copiados
  const N = $('#lista-notas'); N.replaceChildren();
  (p.notas || []).slice().reverse().forEach(n => { const it = el('div', 'item'); it.append(el('span', 'txt', n.texto)); N.append(it); });
  const C = $('#lista-copiados'); C.replaceChildren();
  (p.copiados || []).forEach(txt => { const it = el('div', 'item'); it.append(el('span', 'txt', txt)); it.title = 'Clique para copiar';
    it.onclick = () => navigator.clipboard.writeText(txt); C.append(it); });
  // PC
  if (p.pc) {
    $('#pc-cpu').textContent = Math.round(p.pc.cpu) + '%';
    $('#pc-mem').textContent = Math.round(p.pc.mem) + '%';
    $('#pc-bat').textContent = p.pc.bateria != null ? p.pc.bateria + '%' + (p.pc.carregando ? '⚡' : '') : '—';
  }
  // imersivo
  const it = $('#im-tarefas div'); it.replaceChildren();
  (p.tarefas || []).filter(t => !t.feita).slice(0, 5).forEach(t => it.append(el('div', null, '▸ ' + t.texto)));
  if (p.pc) $('#im-pc div').textContent = `CPU ${Math.round(p.pc.cpu)}% · RAM ${Math.round(p.pc.mem)}%` + (p.pc.bateria != null ? ` · Bateria ${p.pc.bateria}%` : '');
  renderTimers();
}

function renderTimers() {
  const agora = Date.now() / 1000, ativos = (st.painel.timers || []).filter(t => t.fim > agora);
  const T = $('#lista-timers'); T.replaceChildren();
  ativos.forEach(t => {
    const it = el('div', 'item'), info = el('div', 'txt');
    info.append(el('span', null, '⏱ ' + t.nome));
    const bar = el('div', 'barra-progresso'), fill = el('i'); fill.style.width = (100 * (1 - (t.fim - agora) / t.total)) + '%';
    bar.append(fill); info.append(bar);
    const x = el('button', 'x', '✕'); x.onclick = () => enviar({ tipo: 'cancelar_timer', id: t.id });
    it.append(info, el('span', 'meta', fmtTempo(t.fim - agora)), x); T.append(it);
  });
  $('#timer-mini').textContent = ativos.length ? '⏱ ' + fmtTempo(Math.min(...ativos.map(t => t.fim - agora))) : '';
}

// ---------- Memória (mapa de ideias) ----------
function renderMemoria() {
  const L = $('#lista-memoria'); L.replaceChildren();
  st.memoria.forEach(f => { const it = el('div', 'item'), x = el('button', 'x', '✕');
    x.onclick = () => enviar({ tipo: 'esquecer', fato: f }); it.append(el('span', 'txt', f), x); L.append(it); });
  const cv = $('#mapa-memoria'), c = cv.getContext('2d'), W = cv.width, H = cv.height;
  c.clearRect(0, 0, W, H);
  const n = st.memoria.length, cx = W / 2, cy = H / 2;
  st.memoria.slice(-12).forEach((f, i, arr) => {
    const a = (i / arr.length) * Math.PI * 2, x = cx + Math.cos(a) * W * 0.36, y = cy + Math.sin(a) * H * 0.36;
    c.strokeStyle = 'rgba(79,227,255,.3)'; c.beginPath(); c.moveTo(cx, cy); c.lineTo(x, y); c.stroke();
    c.fillStyle = 'rgba(79,227,255,.85)'; c.beginPath(); c.arc(x, y, 4, 0, 7); c.fill();
    c.fillStyle = '#9fd6e6'; c.font = '10px Segoe UI'; c.textAlign = x < cx ? 'right' : 'left';
    c.fillText(f.length > 28 ? f.slice(0, 27) + '…' : f, x + (x < cx ? -7 : 7), y + 3);
  });
  c.fillStyle = '#4fe3ff'; c.beginPath(); c.arc(cx, cy, n ? 9 : 6, 0, 7); c.fill();
  c.fillStyle = '#dff7ff'; c.textAlign = 'center'; c.font = '11px Segoe UI'; c.fillText('Você', cx, cy - 14);
}

// ---------- Ajustes ----------
const PERMS = { desligar_pc: 'Desligar o PC', organizar_arquivos: 'Organizar/limpar arquivos', fechar_programas: 'Fechar programas', claude_code: 'Abrir Claude Code / Codex' };
function preencherAjustes(m) {
  const sm = $('#sel-mic'); sm.replaceChildren();
  const auto = el('option', null, 'Automático (ignora microfones virtuais)'); auto.value = ''; sm.append(auto);
  (m.microfones || []).forEach(n => { const o = el('option', null, n); o.value = n; sm.append(o); });
  const sv = $('#sel-voz'); sv.replaceChildren();
  Object.entries(m.vozes).forEach(([id, [nome, desc]]) => { const o = el('option', null, nome); o.value = id; o.title = desc; sv.append(o); });
  const se = $('#sel-estilo'); se.replaceChildren();
  Object.entries(m.estilos || {}).forEach(([id, nome]) => { const o = el('option', null, nome); o.value = id; se.append(o); });
  $$('[data-cfg]').forEach(inp => {
    const v = st.config[inp.dataset.cfg];
    if (inp.type === 'checkbox') inp.checked = !!v; else inp.value = v ?? '';
  });
  const P = $('#permissoes'); P.replaceChildren();
  Object.entries(PERMS).forEach(([k, nome]) => {
    const linha = el('div', 'perm'), s = el('select');
    [['perguntar', 'Perguntar antes'], ['sempre', 'Pode fazer'], ['nunca', 'Nunca']].forEach(([v, t]) => { const o = el('option', null, t); o.value = v; s.append(o); });
    s.value = (st.config.permissoes || {})[k] || 'perguntar';
    s.onchange = () => enviar({ tipo: 'config', chave: 'permissoes', valor: { ...(st.config.permissoes || {}), [k]: s.value } });
    linha.append(el('span', null, nome), s); P.append(linha);
  });
}
$$('[data-cfg]').forEach(inp => inp.addEventListener('change', () =>
  enviar({ tipo: 'config', chave: inp.dataset.cfg, valor: inp.type === 'checkbox' ? inp.checked : inp.value })));
$('#btn-testar-voz').onclick = () => enviar({ tipo: 'testar_voz' });
$('#btn-chave').onclick = () => { const k = $('#campo-chave').value.trim(); if (!k) return;
  enviar({ tipo: 'config', chave: 'chave_api', valor: { provedor: $('#sel-provedor').value, chave: k } }); $('#campo-chave').value = ''; };

// ---------- Interações ----------
const SUGESTOES = ['toca lofi para estudar', 'timer de 10 minutos para a pizza', 'vai chover hoje?', 'quanto está o dólar?',
  'me lembra de beber água em 1 hora', 'como está meu PC?', 'notícias de hoje', 'organiza minha área de trabalho',
  'modo estudo', 'conta uma piada', 'quantos dias faltam pro Natal?', 'gera uma senha de 20'];
SUGESTOES.forEach(s => { const b = el('button', null, s); b.onclick = () => pedir(s); $('#sugestoes').append(b); });

function pedir(texto) { if (texto.trim()) enviar({ tipo: 'texto', texto }); }
$('#entrada').onsubmit = e => { e.preventDefault(); pedir($('#campo').value); $('#campo').value = ''; };
$('#nova-tarefa').onsubmit = e => { e.preventDefault(); const v = $('#campo-tarefa').value.trim(); if (v) pedir('adiciona a tarefa ' + v); $('#campo-tarefa').value = ''; };
$('#btn-parar').onclick = () => enviar({ tipo: 'cancelar' });
$('#btn-agua').onclick = () => enviar({ tipo: 'agua' });
$('#agua-mini').onclick = () => enviar({ tipo: 'agua' });
$('#btn-imersivo').onclick = () => api.imersivo(true);
$('#im-sair').onclick = () => window.close();
document.addEventListener('keydown', e => { if (e.key === 'Escape') IMERSIVO ? window.close() : api.expandir(false); });
$$('#abas button').forEach(b => b.onclick = () => {
  $$('#abas button').forEach(x => x.classList.toggle('ativa', x === b));
  $$('.aba').forEach(a => a.classList.toggle('ativa', a.id === 'aba-' + b.dataset.aba));
  if (b.dataset.aba === 'memoria') renderMemoria();
});

// expandir ao passar o mouse; recolher ao sair (com pequena espera)
let recolher;
$('#barra').addEventListener('mouseenter', () => { clearTimeout(recolher); if (!document.body.classList.contains('aberto')) api.expandir(true); });
$('#barra').addEventListener('mouseleave', () => {
  recolher = setTimeout(() => { if (document.activeElement?.tagName !== 'INPUT' && document.activeElement?.tagName !== 'SELECT') api.expandir(false); }, 700);
});
api.aoExpandir(sim => { document.body.classList.toggle('aberto', sim); if (sim) setTimeout(() => $('#campo').focus(), 50); });

// relógio
function tic() {
  const d = new Date(), hm = d.toLocaleTimeString('pt-BR', { hour: '2-digit', minute: '2-digit' });
  $('#relogio').textContent = hm; $('#im-relogio').textContent = hm;
  $('#im-data').textContent = d.toLocaleDateString('pt-BR', { weekday: 'long', day: 'numeric', month: 'long' });
  renderTimers();
}
setInterval(tic, 1000); tic();
setEstado('offline'); conectar(); requestAnimationFrame(animar);
