// What the Drowse window may ask of the app.
const { contextBridge, ipcRenderer } = require("electron");

contextBridge.exposeInMainWorld("drowse", {
  show: (name, url) => ipcRenderer.invoke("show", name, url),
  bounds: (rect) => ipcRenderer.invoke("bounds", rect),
  read: (route) => ipcRenderer.invoke("service", route),
  post: (route, body) => ipcRenderer.invoke("service-post", route, body),
  serviceUrl: () => ipcRenderer.invoke("service-url"),
  openExternal: (url) => ipcRenderer.invoke("open-external", url),
  youtubeUnfinished: () => ipcRenderer.invoke("youtube-unfinished"),
  netflixHistory: (fresh) => ipcRenderer.invoke("netflix-history", fresh),
  onGo: (callback) => ipcRenderer.on("go", (_e, page) => callback(page)),
  onFullScreen: (callback) => ipcRenderer.on("full-screen", (_e, on) => callback(on)),
});
