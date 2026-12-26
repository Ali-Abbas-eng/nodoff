// Gives the Drowse scripts on Netflix and YouTube, and only them, a way to reach the app.
// They run in their own world (999); the site's own scripts cannot see this.
const { contextBridge, ipcRenderer } = require("electron");

contextBridge.exposeInIsolatedWorld(999, "drowseHost", {
  send: (message) => ipcRenderer.invoke("site-send", message),
  get: (key) => ipcRenderer.invoke("kv-get", key),
  set: (items) => ipcRenderer.invoke("kv-set", items),
  remove: (key) => ipcRenderer.invoke("kv-remove", key),
});
