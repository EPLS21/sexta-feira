const { contextBridge, ipcRenderer } = require('electron');

contextBridge.exposeInMainWorld('sexta', {
  expandir: sim => ipcRenderer.send('expandir', sim),
  imersivo: sim => ipcRenderer.send('imersivo', sim),
  telaCheia: sim => ipcRenderer.send('tela_cheia', sim),
  notificar: (titulo, texto) => ipcRenderer.send('notificar', { titulo, texto }),
  aoExpandir: fn => ipcRenderer.on('expandido', (_e, sim) => fn(sim)),
});
