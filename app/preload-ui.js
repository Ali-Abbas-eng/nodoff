// What the Drowse window may ask of the app.
const { contextBridge, ipcRenderer } = require("electron");

contextBridge.exposeInMainWorld("drowse", {
  show: (name, url) => ipcRenderer.invoke("show", name, url),
  bounds: (rect) => ipcRenderer.invoke("bounds", rect),
  read: (route) => ipcRenderer.invoke("service", route),
  post: (route, body) => ipcRenderer.invoke("service-post", route, body),
  serviceUrl: () => ipcRenderer.invoke("service-url"),
  openExternal: (url) => ipcRenderer.invoke("open-external", url),
  driveStatus: () => ipcRenderer.invoke("drive-status"),
  driveConnect: (form) => ipcRenderer.invoke("drive-connect", form),
  driveDisconnect: () => ipcRenderer.invoke("drive-disconnect"),
  driveLibrary: () => ipcRenderer.invoke("drive-library"),
  driveUrl: (libraryPath) => ipcRenderer.invoke("drive-url", libraryPath),
  search: (query) => ipcRenderer.invoke("search", query),
  setTmdbKey: (key) => ipcRenderer.invoke("tmdb-key", key),
  hasTmdbKey: () => ipcRenderer.invoke("has-tmdb-key"),
  aiStatus: () => ipcRenderer.invoke("ai-status"),
  aiPull: () => ipcRenderer.invoke("ai-pull"),
  episodes: (tmdb) => ipcRenderer.invoke("episodes", tmdb),
  report: (body) => ipcRenderer.invoke("report", body),
  resumed: (body) => ipcRenderer.invoke("resumed", body),
  youtubeUnfinished: () => ipcRenderer.invoke("youtube-unfinished"),
  netflixHistory: (fresh) => ipcRenderer.invoke("netflix-history", fresh),
  onGo: (callback) => ipcRenderer.on("go", (_e, page) => callback(page)),
  onFullScreen: (callback) => ipcRenderer.on("full-screen", (_e, on) => callback(on)),
});
