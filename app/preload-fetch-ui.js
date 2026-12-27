// The download browser's toolbar: back, forward, the address and what the download is doing.
const { contextBridge, ipcRenderer } = require("electron");

contextBridge.exposeInMainWorld("fetchUi", {
  nav: (what, url) => ipcRenderer.invoke("fetch-nav", what, url),
  onUrl: (callback) => ipcRenderer.on("fetch-url", (_e, state) => callback(state)),
  onState: (callback) => ipcRenderer.on("fetch-state", (_e, state) => callback(state)),
});
