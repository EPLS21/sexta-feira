// Sexta-feira — interface (Electron).
// Uma "barra" no topo da tela que expande ao passar o mouse, um modo imersivo em tela cheia
// e um ícone na bandeja. O núcleo em Python é iniciado automaticamente.
const { app, BrowserWindow, ipcMain, screen, Tray, Menu, nativeImage, Notification, globalShortcut } = require('electron');
const path = require('path');
const fs = require('fs');
const { spawn } = require('child_process');

const RAIZ = path.resolve(__dirname, '..');
const TAM = { fechado: { w: 300, h: 44 }, aberto: { w: 440, h: 600 } };
let barra, imersivo, tray, nucleo;

function acharPython() {
  if (process.env.SEXTA_PYTHON) return process.env.SEXTA_PYTHON;
  const win = path.join(RAIZ, '.venv', 'Scripts', 'python.exe');
  const nix = path.join(RAIZ, '.venv', 'bin', 'python');
  if (fs.existsSync(win)) return win;
  if (fs.existsSync(nix)) return nix;
  return process.platform === 'win32' ? 'python' : 'python3';
}

function iniciarNucleo() {
  if (process.env.SEXTA_SEM_NUCLEO) return;
  nucleo = spawn(acharPython(), ['-m', 'sexta'], { cwd: RAIZ, env: { ...process.env, PYTHONIOENCODING: 'utf-8' } });
  nucleo.stdout.on('data', d => process.stdout.write(`[núcleo] ${d}`));
  nucleo.stderr.on('data', d => process.stderr.write(`[núcleo] ${d}`));
  nucleo.on('exit', code => console.log(`[núcleo] saiu (${code})`));
}

function posicaoBarra(w, h) {
  const area = screen.getPrimaryDisplay().workArea;
  return { x: Math.round(area.x + (area.width - w) / 2), y: area.y, width: w, height: h };
}

function criarBarra() {
  barra = new BrowserWindow({
    ...posicaoBarra(TAM.fechado.w, TAM.fechado.h),
    frame: false, transparent: true, resizable: false, movable: false, skipTaskbar: true,
    alwaysOnTop: true, hasShadow: false, focusable: true, show: false,
    webPreferences: { preload: path.join(__dirname, 'preload.js') },
  });
  barra.setAlwaysOnTop(true, 'screen-saver');
  barra.setVisibleOnAllWorkspaces(true);
  barra.loadFile(path.join(__dirname, 'index.html'));
  barra.once('ready-to-show', () => barra.showInactive());
}

function criarImersivo() {
  if (imersivo && !imersivo.isDestroyed()) { imersivo.focus(); return; }
  const d = screen.getPrimaryDisplay().bounds;
  imersivo = new BrowserWindow({
    x: d.x, y: d.y, width: d.width, height: d.height, frame: false, fullscreen: true, backgroundColor: '#02060b',
    webPreferences: { preload: path.join(__dirname, 'preload.js') },
  });
  imersivo.loadFile(path.join(__dirname, 'index.html'), { query: { modo: 'imersivo' } });
}

function criarTray() {
  const icone = nativeImage.createFromPath(path.join(__dirname, 'icone.png'));
  tray = new Tray(icone.isEmpty() ? nativeImage.createEmpty() : icone.resize({ width: 16, height: 16 }));
  tray.setToolTip('Sexta-feira');
  tray.setContextMenu(Menu.buildFromTemplate([
    { label: 'Abrir painel', click: () => expandir(true) },
    { label: 'Modo imersivo', click: criarImersivo },
    { type: 'separator' },
    { label: 'Esconder / mostrar barra', click: () => (barra.isVisible() ? barra.hide() : barra.showInactive()) },
    { label: 'Sair', click: () => app.quit() },
  ]));
  tray.on('click', () => expandir(true));
}

let aberto = false;
function expandir(sim) {
  if (!barra || barra.isDestroyed()) return;
  aberto = sim;
  const t = sim ? TAM.aberto : TAM.fechado;
  barra.setBounds(posicaoBarra(t.w, t.h), false);
  barra.webContents.send('expandido', sim);
  if (sim) barra.focus();
}

ipcMain.on('expandir', (_e, sim) => expandir(sim));
ipcMain.on('imersivo', (_e, sim) => (sim ? criarImersivo() : imersivo && !imersivo.isDestroyed() && imersivo.close()));
ipcMain.on('notificar', (_e, { titulo, texto }) => new Notification({ title: titulo, body: texto, silent: true }).show());

// O núcleo avisa quando um jogo ou vídeo está em tela cheia: a barra some sozinha.
ipcMain.on('tela_cheia', (_e, sim) => {
  if (!barra || barra.isDestroyed() || aberto) return;
  if (sim && barra.isVisible()) barra.hide();
  else if (!sim && !barra.isVisible()) barra.showInactive();
});

app.whenReady().then(() => {
  iniciarNucleo();
  criarBarra();
  criarTray();
  globalShortcut.register('CommandOrControl+Alt+F', () => criarImersivo());
});

app.on('window-all-closed', e => e.preventDefault());
app.on('will-quit', () => { globalShortcut.unregisterAll(); if (nucleo) nucleo.kill(); });
