// Soru Makinesi desktop app: a small window around the quiz page on your own AI server.
// Security: no Node access in the page, only the configured server is loaded inside the app,
// every other link opens in the normal browser.
const { app, BrowserWindow, Menu, shell, ipcMain } = require("electron");
const fs = require("fs");
const path = require("path");

const CONFIG = path.join(app.getPath("userData"), "config.json");
let win;

function readServer() {
  try { return JSON.parse(fs.readFileSync(CONFIG, "utf8")).server || ""; } catch { return ""; }
}

function writeServer(url) {
  fs.mkdirSync(path.dirname(CONFIG), { recursive: true });
  fs.writeFileSync(CONFIG, JSON.stringify({ server: url }, null, 1));
}

function openSettings(error = "") {
  win.loadFile(path.join(__dirname, "settings.html"), { query: { current: readServer(), error } })
    .catch(() => {});
}

function openQuiz() {
  const server = readServer();
  if (!server) return openSettings();
  // Failures are handled once, in did-fail-load (calling openSettings here too caused a load loop and a crash).
  win.loadURL(server).catch(() => {});
}

function createWindow() {
  win = new BrowserWindow({
    width: 1000, height: 820, minWidth: 420, backgroundColor: "#14213d", title: "Soru Makinesi",
    webPreferences: { contextIsolation: true, nodeIntegration: false, sandbox: true,
                      preload: path.join(__dirname, "preload.js") },
  });
  win.webContents.setWindowOpenHandler(({ url }) => { shell.openExternal(url); return { action: "deny" }; });
  win.webContents.on("will-navigate", (e, url) => {
    const server = readServer();
    if (url.startsWith("file://") || (server && url.startsWith(server))) return;
    e.preventDefault(); shell.openExternal(url);
  });
  win.webContents.on("did-fail-load", (_e, code, desc, url, isMainFrame) => {
    // -3 = ERR_ABORTED: a load was replaced by another one. Not a real failure; reacting to it loops forever.
    if (!isMainFrame || code === -3 || !url || url.startsWith("file://")) return;
    openSettings(`Sunucuya ulasilamadi (${desc}). Sunucu acik mi, adres dogru mu? Disaridaysan Tailscale acik mi?`);
  });
  openQuiz();
}

ipcMain.handle("save-server", (_e, url) => {
  let u;
  try { u = new URL(url); } catch { return "Adres gecersiz. Ornek: https://jenkinsaiserver.xxxx.ts.net"; }
  if (!["http:", "https:"].includes(u.protocol)) return "Adres http:// ya da https:// ile baslamali.";
  writeServer(u.origin + "/");
  openQuiz();
  return "";
});

const menu = Menu.buildFromTemplate([
  ...(process.platform === "darwin" ? [{ role: "appMenu" }] : []),
  { label: "Soru Makinesi", submenu: [
      { label: "Sunucu adresini degistir", click: () => openSettings() },
      { label: "Yenile", accelerator: "CmdOrCtrl+R", click: () => openQuiz() },
      { type: "separator" }, { role: "quit", label: "Cikis" } ] },
  { role: "editMenu" },
  { role: "viewMenu" },
]);

app.whenReady().then(() => {
  Menu.setApplicationMenu(menu);
  createWindow();
  app.on("activate", () => { if (BrowserWindow.getAllWindows().length === 0) createWindow(); });
});
app.on("window-all-closed", () => { if (process.platform !== "darwin") app.quit(); });
