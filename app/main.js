// Drowse: a streaming app that notices when you fall asleep.
// The window and the sites run here; listening, timing and shutting down run in the Python service.
const { app, BrowserWindow, WebContentsView, Menu, Tray, components, ipcMain, nativeImage, net, protocol, safeStorage, session, shell } = require("electron");
const { spawn } = require("node:child_process");
const fs = require("node:fs");
const netflix = require("./netflix");
const youtube = require("./youtube");
const { Drive } = require("./drive");
const { AI } = require("./ai");
const { Search } = require("./search");
const { VPN } = require("./vpn");
const { Fetcher } = require("./fetcher");
const { Streams, rewritePlaylist } = require("./streams");
const path = require("node:path");

const ROOT = path.join(__dirname, "..");
const UI = path.join(__dirname, "ui");
const EXTENSION = path.join(ROOT, "extension");
const DATA = process.env.DROWSE_HOME || path.join(process.env.LOCALAPPDATA || ".", "Drowse");
const PORT = Number(process.env.DROWSE_PORT || 47615);
const SERVICE = `http://127.0.0.1:${PORT}`;
const APP_ORIGIN = "drowse://app";
const SITES = { netflix: "https://www.netflix.com/", youtube: "https://www.youtube.com/" };
const CHROME_UA = `Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/${process.versions.chrome.split(".")[0]}.0.0.0 Safari/537.36`;
// Chromium's brand list: a made-up "GREASE" brand that changes with the version, then Chromium; and
// Google Chrome, as preload-site.js adds it for the page.
const CLIENT_HINTS = (() => {
  const major = Number(process.versions.chrome.split(".")[0]);
  const marks = [" ", "(", ":", "-", ".", "/", ")", ";", "=", "?", "_"];
  const grease = `Not${marks[major % 11]}A${marks[(major + 1) % 11]}Brand`;
  return `"${grease}";v="${["8", "99", "24"][major % 3]}", "Chromium";v="${major}", "Google Chrome";v="${major}"`;
})();
const BRIDGE_WORLD = 999; // where the site scripts that talk to Drowse run, apart from the page

protocol.registerSchemesAsPrivileged([{ scheme: "drowse", privileges: { standard: true, secure: true, supportFetchAPI: true, stream: true } }]);
app.setName("Drowse");
app.setAppUserModelId("Drowse");
app.setPath("userData", path.join(DATA, "browser"));

if (!app.requestSingleInstanceLock()) app.quit();
if (process.env.DROWSE_TEST_RESOLVE) {
  // Tests only: send the streaming sites to a fake local copy.
  app.commandLine.appendSwitch("host-resolver-rules", process.env.DROWSE_TEST_RESOLVE);
  app.commandLine.appendSwitch("ignore-certificate-errors");
}

const drive = new Drive({ data: DATA, rclone: process.env.DROWSE_RCLONE || path.join(DATA, "bin", "rclone.exe") });
const ai = new AI({ data: DATA });
const vpn = new VPN({ data: DATA });
let fetcher = null;
let streams = null;

// A slip in the background must never put a dialog over what you're watching: it goes to a log instead.
process.on("uncaughtException", (error) => {
  try { fs.mkdirSync(DATA, { recursive: true }); fs.appendFileSync(path.join(DATA, "main-errors.log"), `${new Date().toISOString()} ${error.stack ?? error}\n`); } catch {}
});
// Kept like the Proton sign-in: encrypted with a key Windows holds for this user.
const TMDB_FILE = path.join(DATA, "tmdb.bin");
let tmdbKey = null;
function readTmdbKey() {
  if (process.env.DROWSE_TMDB_KEY) return process.env.DROWSE_TMDB_KEY;
  if (tmdbKey === null) { try { tmdbKey = safeStorage.decryptString(fs.readFileSync(TMDB_FILE)); } catch { tmdbKey = ""; } }
  return tmdbKey;
}
let search = null; // made once the app is ready, when the country is known
let lastLibrary = [];
let win = null;
let tray = null;
let service = null;
let quitting = false;
const views = new Map(); // name -> WebContentsView
let shown = null; // name of the view on screen
let bounds = { x: 0, y: 0, width: 0, height: 0 };

// The country set in Windows (Settings, Time & language, Region), for what Netflix offers there.
function homeCountry() {
  try {
    const out = require("node:child_process").execFileSync("reg", ["query", "HKCU\\Control Panel\\International\\Geo", "/v", "Name"], { encoding: "utf8", windowsHide: true });
    const code = out.match(/Name\s+REG_SZ\s+([A-Z]{2})/)?.[1];
    if (code) return code;
  } catch {}
  return (app.getLocaleCountryCode() || "US").toUpperCase();
}

// --- the Python service ---

function pythonw() {
  if (process.env.DROWSE_PYTHON) return process.env.DROWSE_PYTHON;
  return path.join(DATA, "runtime", "pythonw.exe");
}

function startService() {
  service = spawn(pythonw(), ["-m", "drowse", "--parent", String(process.pid)], {
    cwd: ROOT, windowsHide: true, stdio: "ignore",
    env: { ...process.env, DROWSE_HOME: DATA, DROWSE_PORT: String(PORT) },
  });
  service.on("exit", (code) => {
    service = null;
    if (!quitting) setTimeout(startService, 3000); // it should never stop while the app runs
    if (code) console.error("service exited", code);
  });
}

async function ask(route, body, origin = APP_ORIGIN) {
  try {
    const response = await fetch(SERVICE + route, {
      method: "POST", headers: { "Content-Type": "application/json", Origin: origin },
      body: JSON.stringify(body ?? {}), signal: AbortSignal.timeout(4000),
    });
    return response.ok ? await response.json() : null;
  } catch {
    return null; // the service is starting or restarting
  }
}

async function read(route) {
  try {
    const response = await fetch(SERVICE + route, { signal: AbortSignal.timeout(4000) });
    return response.ok ? await response.json() : null;
  } catch {
    return null;
  }
}

// --- small storage for the site scripts (what chrome.storage.local is in the extension) ---

const KV_FILE = path.join(DATA, "app-store.json");
let kv = {};
try { kv = JSON.parse(fs.readFileSync(KV_FILE, "utf8")); } catch { kv = {}; }
function saveKv() {
  fs.mkdirSync(DATA, { recursive: true });
  fs.writeFileSync(KV_FILE + ".tmp", JSON.stringify(kv));
  fs.renameSync(KV_FILE + ".tmp", KV_FILE);
}

// --- sites ---

const siteScript = (name) => fs.readFileSync(path.join(EXTENSION, name), "utf8");
// content.js was written for the extension; in the app the same calls go to Drowse.
const SHIM = `var chrome = { runtime: { id: "drowse", lastError: undefined,
  sendMessage: (message, callback) => drowseHost.send(message).then(callback, () => callback(null)) },
  storage: { local: { get: (key) => drowseHost.get(key), set: (items) => drowseHost.set(items), remove: (key) => drowseHost.remove(key) } } };`;

function siteSession() {
  const s = session.fromPartition("persist:drowse");
  s.setUserAgent(CHROME_UA);
  // The same for the client-hint headers. With its user agent replaced, Electron stops sending them,
  // which real Chrome never does, so they are added, naming the same brands as navigator.userAgentData.
  if (!s.drowseHints) {
    s.drowseHints = true;
    s.webRequest.onBeforeSendHeaders((details, done) => {
      const headers = details.requestHeaders;
      if (details.url.startsWith("https:") && !Object.keys(headers).some((n) => /^sec-ch-ua$/i.test(n))) {
        Object.assign(headers, { "sec-ch-ua": CLIENT_HINTS, "sec-ch-ua-mobile": "?0", "sec-ch-ua-platform": '"Windows"' });
      }
      done({ requestHeaders: headers });
    });
  }
  s.setPermissionRequestHandler((_wc, permission, done) => done(["fullscreen", "media", "mediaKeySystem", "clipboard-sanitized-write"].includes(permission)));
  return s;
}

function inject(view) {
  const wc = view.webContents;
  wc.on("dom-ready", () => {
    let host;
    try { host = new URL(wc.getURL()).hostname; } catch { return; }
    const netflix = host.endsWith("netflix.com");
    if (!netflix && !host.endsWith("youtube.com")) return;
    wc.executeJavaScript(siteScript("page.js")).catch(() => {});
    if (netflix) wc.executeJavaScript(siteScript("flow.js")).catch(() => {});
    wc.executeJavaScriptInIsolatedWorld(BRIDGE_WORLD, [{ code: SHIM + "\n" + siteScript("content.js") }]).catch(() => {});
  });
}

function makeView(name) {
  const site = name in SITES || name === "web";
  const view = new WebContentsView({
    webPreferences: site
      ? { session: siteSession(), preload: path.join(__dirname, "preload-site.js"), contextIsolation: true, sandbox: true, spellcheck: false }
      : { contextIsolation: true, sandbox: true, spellcheck: false },
  });
  view.setBackgroundColor("#121419");
  if (site) inject(view);
  if (name === "netflix") netflix.guard(view, () => { show(null); win?.webContents.send("go", "netflix"); });
  // Links that open a new window stay inside the app, in the same view.
  view.webContents.setWindowOpenHandler(({ url }) => {
    if (/^https?:/.test(url)) view.webContents.loadURL(url);
    return { action: "deny" };
  });
  view.webContents.on("enter-html-full-screen", () => fullScreen(true));
  view.webContents.on("leave-html-full-screen", () => fullScreen(false));
  views.set(name, view);
  return view;
}

function fullScreen(on) {
  if (!win) return;
  win.setFullScreen(on);
  win.webContents.send("full-screen", on);
  setTimeout(place, 150);
}

function place() {
  const view = shown && views.get(shown);
  if (!view || !win) return;
  const [width, height] = win.getContentSize();
  view.setBounds(win.isFullScreen() ? { x: 0, y: 0, width, height } : bounds);
}

function show(name, url) {
  for (const [key, view] of views) {
    if (key !== name) win.contentView.removeChildView(view);
  }
  shown = name;
  if (!name) return;
  const view = views.get(name) ?? makeView(name);
  win.contentView.addChildView(view);
  place();
  const current = view.webContents.getURL();
  if (url && url !== current) view.webContents.loadURL(url);
  else if (!current) view.webContents.loadURL(SITES[name] ?? url ?? "about:blank");
}

// --- window ---

function createWindow() {
  win = new BrowserWindow({
    width: 1280, height: 820, minWidth: 900, minHeight: 600, title: "Drowse", backgroundColor: "#121419",
    show: !process.env.DROWSE_TEST, // tests run it unseen
    icon: path.join(ROOT, "drowse", "drowse.ico"), autoHideMenuBar: true,
    webPreferences: { preload: path.join(__dirname, "preload-ui.js"), contextIsolation: true, sandbox: true, spellcheck: false },
  });
  win.removeMenu();
  // Pinned to the taskbar, it starts Drowse, not a bare Electron.
  win.setAppDetails({
    appId: "Drowse", relaunchDisplayName: "Drowse", appIconPath: path.join(ROOT, "drowse", "drowse.ico"),
    relaunchCommand: [process.execPath, ...(app.isPackaged ? [] : [app.getAppPath()])].map((part) => `"${part}"`).join(" "),
  });
  win.loadURL(`${APP_ORIGIN}/index.html`);
  win.on("resize", place);
  win.on("close", () => { quitting = true; });
  win.on("closed", () => { win = null; app.quit(); });
}

function createTray() {
  tray = new Tray(nativeImage.createFromPath(path.join(ROOT, "drowse", "drowse.ico")));
  tray.setToolTip("Drowse");
  const menu = async () => {
    const state = await read("/api/live");
    return Menu.buildFromTemplate([
      { label: "Open Drowse", click: () => { win?.show(); win?.focus(); } },
      { label: "Sleep mode tonight", type: "checkbox", checked: Boolean(state?.active), click: (item) => ask("/api/switch", { on: item.checked }, SERVICE) },
      { label: "Show me a practice check", click: () => ask("/api/trial", {}, SERVICE) },
      { type: "separator" },
      { label: "Quit Drowse", click: () => app.quit() },
    ]);
  };
  tray.on("click", () => { win?.show(); win?.focus(); });
  tray.on("right-click", async () => tray.popUpContextMenu(await menu()));
}

// --- talking to the window and the sites ---

ipcMain.handle("show", (_e, name, url) => show(name, url));
ipcMain.handle("bounds", (_e, rect) => { bounds = rect; place(); });
ipcMain.handle("service", (_e, route) => read(route));
ipcMain.handle("service-post", (_e, route, body) => ask(route, body, SERVICE));
ipcMain.handle("open-external", (_e, url) => /^https:\/\//.test(url) && shell.openExternal(url));
ipcMain.handle("site-send", (_e, message) => ask(`/${message.to}`, message.body));
ipcMain.handle("kv-get", (_e, key) => ({ [key]: kv[key] }));
ipcMain.handle("kv-set", (_e, items) => { Object.assign(kv, items); saveKv(); });
ipcMain.handle("kv-remove", (_e, key) => { delete kv[key]; saveKv(); });
ipcMain.handle("service-url", () => SERVICE);

// Proton Drive
ipcMain.handle("drive-status", () => drive.connected().catch((error) => ({ ready: false, reason: error.message })));
ipcMain.handle("drive-connect", async (_e, form) => {
  try { await drive.connect(form); return { ok: true }; } catch (error) { return { ok: false, error: error.message }; }
});
ipcMain.handle("drive-disconnect", () => drive.disconnect());
ipcMain.handle("drive-library", async () => {
  try { lastLibrary = await readLibrary(); return { ok: true, titles: lastLibrary }; } catch (error) { return { ok: false, error: error.message, titles: [] }; }
});
// Your Drive library, with the streams you saved in the download browser.
async function readLibrary() {
  const titles = await drive.library();
  return streams ? streams.merge(titles) : titles;
}
ipcMain.handle("drive-url", (_e, libraryPath) => (String(libraryPath).startsWith("stream/")
  ? `${APP_ORIGIN}/stream/${encodeURIComponent(libraryPath.slice(7))}/play`
  : `${APP_ORIGIN}/media/${encodeURIComponent(libraryPath)}`));
ipcMain.handle("stream-download", (_e, id) => streams?.download(String(id)) ?? false);
// Search and the local AI
ipcMain.handle("search", async (_e, query) => {
  try {
    if (!lastLibrary.length && (await drive.connected().catch(() => ({}))).ready) lastLibrary = await readLibrary().catch(() => []);
    return { ok: true, cards: await search.find(query, { library: lastLibrary, netflix: kv["netflix:history"]?.titles ?? [] }) };
  } catch (error) {
    return { ok: false, error: error.message, needsKey: /TMDB key|no TMDB/.test(error.message) };
  }
});
ipcMain.handle("tmdb-key", async (_e, key) => {
  const previous = tmdbKey;
  tmdbKey = String(key).trim();
  try { await search.checkKey(); } catch (error) { tmdbKey = previous; return { ok: false, error: error.message }; }
  fs.mkdirSync(DATA, { recursive: true });
  fs.writeFileSync(TMDB_FILE, safeStorage.encryptString(tmdbKey));
  return { ok: true };
});
ipcMain.handle("has-tmdb-key", () => Boolean(readTmdbKey()));
ipcMain.handle("ai-status", () => ai.status());
ipcMain.handle("ai-pull", () => { ai.pull().catch(() => {}); return ai.status(); });
ipcMain.handle("episodes", (_e, tmdb) => search.episodes(tmdb));

// Downloads: the hidden browser behind Proton VPN, and what happens to the file afterwards.
ipcMain.handle("fetch-start", (_e, card, page) => {
  const clean = {
    tmdb: Number(card?.tmdb), type: card?.type === "tv" ? "tv" : "movie", title: String(card?.title ?? "").slice(0, 200),
    year: Number(card?.year) || null, overview: String(card?.overview ?? "").slice(0, 2000),
    poster: /^https:\/\//.test(card?.poster ?? "") ? card.poster : null,
  };
  if (!clean.tmdb || !clean.title) throw new Error("Not a title");
  return fetcher.start(clean, /^https?:\/\//.test(page ?? "") ? String(page) : undefined);
});
ipcMain.handle("fetch-list", () => fetcher?.list() ?? []);
ipcMain.handle("fetch-password", (_e, id, value) => fetcher.password(String(id), String(value)));
ipcMain.handle("vpn-status", () => ({ ready: vpn.configured() || Boolean(process.env.DROWSE_TEST && process.env.DROWSE_TEST_NO_VPN), server: vpn.server() }));
ipcMain.handle("vpn-save", (_e, text) => { try { vpn.save(String(text)); return { ok: true }; } catch (error) { return { ok: false, error: error.message }; } });
ipcMain.handle("vpn-forget", () => vpn.forget());

// What plays in Drowse's own player is reported like Netflix, so sleep mode and resume points work.
ipcMain.handle("report", (_e, body) => ask("/report", body));
ipcMain.handle("resumed", (_e, body) => ask("/resumed", body));

ipcMain.handle("youtube-unfinished", async () => {
  const result = await youtube.readUnfinished(siteSession()).catch((error) => ({ signedIn: null, videos: [], error: error.message }));
  if (result.signedIn) { kv["youtube:unfinished"] = result; saveKv(); }
  return result.signedIn === null ? { ...(kv["youtube:unfinished"] ?? { videos: [] }), stale: true } : result;
});

// Your Netflix: read in the background, kept between starts, refreshed when older than 10 minutes.
let reading = null;
ipcMain.handle("netflix-history", async (_e, fresh) => {
  const saved = kv["netflix:history"];
  if (saved && !fresh && Date.now() - saved.at < 10 * 60 * 1000) return saved;
  reading ??= netflix.readHistory(siteSession(), (kv["netflix:art"] ??= {}))
    .then((result) => {
      if (result.signedIn) { kv["netflix:history"] = result; saveKv(); }
      const view = views.get("netflix");
      if (view) view.__signedIn = result.signedIn;
      return result;
    })
    .catch((error) => ({ signedIn: null, titles: saved?.titles ?? [], error: error.message }))
    .finally(() => { reading = null; });
  return saved && !fresh ? { ...saved, refreshing: true } : reading;
});

// Opened from a browser tab ("switch to the app?"): carry on with the same page here.
let pendingOpen = null;
let uiReady = false;
function siteFrom(argv) {
  const arg = (argv ?? []).find((a) => typeof a === "string" && a.startsWith("--open="));
  if (!arg) return null;
  try {
    const url = new URL(arg.slice("--open=".length));
    const site = { "www.netflix.com": "netflix", "www.youtube.com": "youtube" }[url.hostname];
    return url.protocol === "https:" && site && !url.username && !url.password ? { site, url: url.href } : null;
  } catch {
    return null;
  }
}
function openSite(target) {
  if (!target) return;
  if (uiReady && win && !win.isDestroyed()) win.webContents.send("watch", target.site, target.url);
  else pendingOpen = target;
}
ipcMain.handle("take-open", () => { uiReady = true; const target = pendingOpen; pendingOpen = null; return target; });
openSite(siteFrom(process.argv));

app.on("second-instance", (_event, argv) => {
  if (!win) return;
  if (!process.env.DROWSE_TEST) { // tests run it unseen
    if (win.isMinimized()) win.restore();
    win.show();
    win.focus();
  }
  openSite(siteFrom(argv));
});

app.on("before-quit", () => { quitting = true; if (fetcher) fetcher.quitting = true; drive.stop(); ai.stop(); vpn.stop(); });

app.whenReady().then(async () => {
  protocol.handle("drowse", async (request) => {
    const { pathname } = new URL(request.url);
    if (pathname.startsWith("/media/")) {
      // Videos from your Drive, passed through from rclone with their byte ranges, so seeking works.
      await drive.serve();
      const range = request.headers.get("range");
      const libraryPath = decodeURIComponent(pathname.slice(7));
      const response = await net.fetch(drive.url(libraryPath), { headers: range ? { range } : {} });
      if (!/\.m3u8$/i.test(libraryPath) || !response.ok) return response;
      // A downloaded stream's playlist names its files beside it: send those through here too.
      const folder = libraryPath.includes("/") ? libraryPath.slice(0, libraryPath.lastIndexOf("/") + 1) : "";
      const base = `https://library.invalid/${folder.split("/").map(encodeURIComponent).join("/")}`;
      const text = rewritePlaylist(await response.text(), base, (url) => {
        const name = decodeURIComponent(new URL(url).pathname.slice(1));
        return `${APP_ORIGIN}/media/${encodeURIComponent(name)}`;
      });
      return new Response(text, { headers: { "content-type": "application/vnd.apple.mpegurl" } });
    }
    if (pathname.startsWith("/stream/") && streams) return streams.serve(request, decodeURIComponent(pathname.slice(8)));
    const file = path.normalize(path.join(UI, decodeURIComponent(pathname)));
    if (!file.startsWith(UI + path.sep)) return new Response("", { status: 404 });
    return net.fetch(require("node:url").pathToFileURL(file).toString());
  });
  search = new Search({ key: readTmdbKey, ai, region: homeCountry() });
  fetcher = new Fetcher({
    data: DATA, drive, vpn, ai, search,
    ui: () => (win && !win.isDestroyed() ? win.webContents : null),
    onLibraryChanged: async () => { lastLibrary = await readLibrary().catch(() => lastLibrary); },
  });
  streams = new Streams({
    data: DATA, fetcher, drive,
    ui: () => (win && !win.isDestroyed() ? win.webContents : null),
    onLibraryChanged: async () => { lastLibrary = await readLibrary().catch(() => lastLibrary); },
  });
  fetcher.streams = streams;
  if (!process.env.DROWSE_NO_SERVICE) startService();
  // How to start Drowse, for the browsers' "switch to the app?" (drowse/native.py reads it).
  try {
    fs.mkdirSync(DATA, { recursive: true });
    fs.writeFileSync(path.join(DATA, "launch.json"), JSON.stringify({ exe: process.execPath, args: app.isPackaged ? [] : [app.getAppPath()] }, null, 2));
  } catch (error) {
    console.error("launch.json", error.message);
  }
  createWindow();
  if (!process.env.DROWSE_TEST) createTray();
  // Netflix's protected video needs the Widevine module, which arrives on first start.
  components.whenReady().catch((error) => console.error("widevine", error.message));
});

app.on("window-all-closed", () => app.quit());
