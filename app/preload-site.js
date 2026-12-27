// Gives the Drowse scripts on Netflix and YouTube, and only them, a way to reach the app.
// They run in their own world (999); the site's own scripts cannot see this.
const { contextBridge, ipcRenderer } = require("electron");

contextBridge.exposeInIsolatedWorld(999, "drowseHost", {
  send: (message) => ipcRenderer.invoke("site-send", message),
  get: (key) => ipcRenderer.invoke("kv-get", key),
  set: (items) => ipcRenderer.invoke("kv-set", items),
  remove: (key) => ipcRenderer.invoke("kv-remove", key),
});

// The sites see a user agent that says Chrome (main.js). Chromium's other description of itself,
// navigator.userAgentData, must agree, or sign-in checks such as Netflix's reject the browser.
contextBridge.executeInMainWorld({
  func: () => {
    const proto = globalThis.NavigatorUAData?.prototype;
    if (!proto) return;
    const add = (list, full) => list.some((b) => b.brand === "Google Chrome") ? list
      : [...list, { brand: "Google Chrome", version: (list.find((b) => b.brand === "Chromium") ?? list[0]).version }];
    const brands = Object.getOwnPropertyDescriptor(proto, "brands");
    Object.defineProperty(proto, "brands", { ...brands, get() { return add(brands.get.call(this)); } });
    const high = proto.getHighEntropyValues;
    const patched = { async getHighEntropyValues(hints) {
      const values = await high.call(this, hints);
      if (values.brands) values.brands = add(values.brands);
      if (values.fullVersionList) values.fullVersionList = add(values.fullVersionList);
      return values;
    } }.getHighEntropyValues;
    Object.defineProperty(proto, "getHighEntropyValues", { value: patched, writable: true, configurable: true });
    const toJSON = proto.toJSON;
    if (toJSON) Object.defineProperty(proto, "toJSON", { value: function () { const v = toJSON.call(this); v.brands = add(v.brands); return v; }, writable: true, configurable: true });
  },
});
