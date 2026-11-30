// The only bridge between the settings page and the app: save the server address.
const { contextBridge, ipcRenderer } = require("electron");
contextBridge.exposeInMainWorld("soru", { saveServer: (url) => ipcRenderer.invoke("save-server", url) });
