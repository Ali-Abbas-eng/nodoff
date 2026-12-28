// Finding a film or show you don't have: a small browser through Proton VPN where you click through to the
// file yourself, while Drowse records the steps. The moment the download starts the window disappears; then
// Drowse unpacks it, works out which film or episodes it is, uploads it to your Library and makes it playable.
const { BrowserWindow, WebContentsView, ipcMain, safeStorage, session: sessions } = require("electron");
const crypto = require("node:crypto");
const fs = require("node:fs");
const path = require("node:path");
const { unpackAll, walk } = require("./unpack");
const { normal } = require("./search");

const SEARCH_ENGINES = /(^|\.)(google|bing|duckduckgo|yahoo|yandex|startpage|ecosia|qwant|baidu|search\.brave)\.[a-z.]+$/i;
const TOOLBAR = 52;

const safe = (name) => String(name).replace(/[<>:"/\\|?*\x00-\x1f]+/g, " ").replace(/\s+/g, " ").trim().replace(/[. ]+$/, "");
const pad = (n) => String(n).padStart(2, "0");

class Fetcher {
  constructor({ data, drive, vpn, ai, search, ui, onLibraryChanged }) {
    Object.assign(this, { data, drive, vpn, ai, search, ui, onLibraryChanged });
    // Learned sites and the archive passwords typed for them: kept apart from what web pages can reach,
    // encrypted with the key Windows holds for this user.
    this.storeFile = path.join(data, "fetch", "store.bin");
    try { this.kv = JSON.parse(safeStorage.decryptString(fs.readFileSync(this.storeFile))); } catch { this.kv = {}; }
    this.jobs = new Map(); // id -> job
    this.session = sessions.fromPartition("persist:fetch");
    this.session.setUserAgent(sessions.fromPartition("persist:drowse").getUserAgent());
    this.session.on("will-download", (_e, item, wc) => this.downloading(item, wc));
    ipcMain.handle("fetch-nav", (e, what, url) => this.navigate(e.sender, what, url));
    ipcMain.on("fetch-record", (e, step) => this.record(e.sender, step));
  }

  // The download browser, saved streams playing and streams downloading all share one tunnel. It closes
  // when the last of them lets go.
  async useVpn(tag) {
    this.vpnUsers ??= new Set();
    this.vpnUsers.add(tag);
    if (this.vpnOn) return;
    try {
      this.vpnStarting ??= this.vpn.attach(this.session).then(() => { this.vpnOn = true; }).finally(() => { this.vpnStarting = null; });
      await this.vpnStarting;
    } catch (error) {
      this.vpnUsers.delete(tag);
      throw error;
    }
  }

  releaseVpn(tag) {
    if (!this.vpnUsers?.delete(tag) || this.vpnUsers.size) return;
    this.vpn.detach(this.session);
    this.vpnOn = false;
  }

  saveKv() {
    fs.mkdirSync(path.dirname(this.storeFile), { recursive: true });
    fs.writeFileSync(this.storeFile + ".tmp", safeStorage.encryptString(JSON.stringify(this.kv)));
    fs.renameSync(this.storeFile + ".tmp", this.storeFile);
  }

  list() {
    return [...this.jobs.values()].map(({ id, key, phase, progress, message, title }) => ({ id, key, phase, progress, message, title }));
  }

  update(job, changes) {
    Object.assign(job, changes);
    this.ui()?.send("fetch-update", this.list());
    if (job.toolbar && !job.toolbar.isDestroyed()) {
      job.toolbar.webContents.send("fetch-state", {
        phase: job.phase, message: job.message, vpn: job.vpn, title: job.title,
        streams: job.streams?.size ?? 0, tv: job.card.type === "tv", guess: job.guess ?? null,
      });
    }
  }

  jobFor(webContents) {
    // A closed window or view may already have let go of its page: treat any failure as "not this one".
    const same = (get) => { try { const wc = get(); return Boolean(wc) && !wc.isDestroyed() && wc === webContents; } catch { return false; } };
    for (const job of this.jobs.values()) {
      if (same(() => job.view?.webContents) || same(() => (job.toolbar?.isDestroyed() ? null : job.toolbar?.webContents))) return job;
    }
    return null;
  }

  // --- where to start: the site you used for this kind of thing before, with the title already searched ---

  startUrl(card) {
    const query = [card.title, card.year].filter(Boolean).join(" ");
    const sources = (this.kv.sources ?? []).filter((s) => s.kind === card.type || !s.kind).sort((a, b) => b.uses - a.uses || b.last - a.last);
    const best = sources[0];
    if (best?.template) return best.template.replace("{q}", encodeURIComponent(query));
    if (best?.start) return best.start;
    if (process.env.DROWSE_TEST && process.env.DROWSE_TEST_START) return process.env.DROWSE_TEST_START.replace("{q}", encodeURIComponent(query));
    return `https://duckduckgo.com/?q=${encodeURIComponent(query)}`;
  }

  // `page`: open that page instead of searching, to find a saved stream again when its address has expired.
  async start(card, page) {
    const key = `${card.type}:${card.tmdb}`;
    const existing = [...this.jobs.values()].find((j) => j.key === key && j.window && !["done", "failed"].includes(j.phase));
    if (existing) {
      if (existing.phase === "browsing" && !existing.window.isDestroyed()) { existing.window.show(); existing.window.focus(); }
      return existing.id;
    }
    const id = crypto.randomUUID();
    const dir = path.join(this.data, "fetch", id);
    fs.mkdirSync(path.join(dir, "steps"), { recursive: true });
    const job = { id, key, card, dir, title: card.title, phase: "browsing", progress: null, message: "Connecting to Proton VPN…", steps: [], items: new Set(), shots: 0, vpn: "connecting", streams: new Map() };
    this.jobs.set(id, job);
    this.update(job, {});
    this.openWindow(job);
    try {
      await this.useVpn(`job:${id}`);
      this.update(job, { vpn: `Proton VPN${this.vpn.server() ? `: ${this.vpn.server()}` : ""}`, message: "Play it here and click Watch in Drowse, or download the file." });
      job.view.webContents.loadURL(/^https?:\/\//.test(page ?? "") ? page : this.startUrl(card));
    } catch (error) {
      this.update(job, { vpn: "off", message: error.message });
      job.view.webContents.loadURL(`data:text/html;charset=utf-8,${encodeURIComponent(`<body style="background:#121419;color:#ece8e1;font:16px Segoe UI;padding:40px"><h2>No connection</h2><p>${error.message.replace(/</g, "&lt;")}</p><p>Nothing goes out without Proton VPN.</p></body>`)}`);
    }
    return id;
  }

  openWindow(job) {
    const win = new BrowserWindow({
      width: 1100, height: 800, title: `Drowse · find ${job.card.title}${job.card.year ? ` (${job.card.year})` : ""}`, backgroundColor: "#121419",
      autoHideMenuBar: true, show: !process.env.DROWSE_TEST,
      webPreferences: { preload: path.join(__dirname, "preload-fetch-ui.js"), contextIsolation: true, sandbox: true },
    });
    win.removeMenu();
    win.loadURL(`drowse://app/fetch.html`);
    const view = new WebContentsView({ webPreferences: { session: this.session, preload: path.join(__dirname, "preload-record.js"), contextIsolation: true, sandbox: true, spellcheck: false } });
    win.contentView.addChildView(view);
    const place = () => { const [w, h] = win.getContentSize(); view.setBounds({ x: 0, y: TOOLBAR, width: w, height: Math.max(0, h - TOOLBAR) }); };
    win.on("resize", place);
    place();
    view.webContents.setWindowOpenHandler(({ url }) => { view.webContents.loadURL(url); return { action: "deny" }; });
    const nav = (url) => {
      this.record(view.webContents, { kind: "visit", url });
      win.webContents.send("fetch-url", { url, back: view.webContents.navigationHistory.canGoBack(), forward: view.webContents.navigationHistory.canGoForward() });
    };
    view.webContents.on("did-navigate", (_e, url) => nav(url));
    view.webContents.on("did-navigate-in-page", (_e, url) => nav(url));
    view.webContents.on("did-finish-load", () => this.shot(job));
    win.on("closed", () => { try { if (view.webContents && !view.webContents.isDestroyed()) view.webContents.close(); } catch {} });
    win.on("close", (event) => {
      if (this.quitting) return;
      // Closing the window while it downloads just hides it; before that, it gives up the search.
      if (job.items.size || ["unpacking", "matching", "uploading", "password"].includes(job.phase)) { event.preventDefault(); win.hide(); return; }
      if (job.phase === "browsing") this.finish(job, "failed", "You closed the window");
    });
    win.webContents.on("did-finish-load", () => this.update(job, {}));
    Object.assign(job, { window: win, view, toolbar: win });
  }

  navigate(sender, what, url) {
    const job = this.jobFor(sender);
    if (!job) return;
    const wc = job.view.webContents;
    if (what === "back" && wc.navigationHistory.canGoBack()) wc.navigationHistory.goBack();
    if (what === "forward" && wc.navigationHistory.canGoForward()) wc.navigationHistory.goForward();
    if (what === "reload") wc.reload();
    if (what === "cancel") { job.window.destroy(); this.finish(job, "failed", "Cancelled"); }
    if (what === "watch") {
      let episode = {};
      try { episode = JSON.parse(url || "{}"); } catch {}
      return this.streams.watch(job, { season: Number(episode.season), episode: Number(episode.episode) })
        .then(() => ({ ok: true }), (error) => { this.update(job, { message: error.message }); return { ok: false, error: error.message }; });
    }
    if (what === "go" && url) {
      const target = /^https?:\/\//i.test(url) ? url : /^[\w-]+(\.[\w-]+)+(\/|$)/.test(url) ? `https://${url}` : `https://duckduckgo.com/?q=${encodeURIComponent(url)}`;
      wc.loadURL(target);
    }
  }

  // --- the recording: addresses, clicks, what you typed (never passwords), and a picture of each page ---

  record(sender, step) {
    const job = this.jobFor(sender);
    if (!job || job.phase !== "browsing" && step.kind !== "visit") return;
    const entry = { at: Date.now(), ...step };
    if (step.kind === "visit") {
      const last = job.steps.at(-1);
      if (last?.kind === "visit" && last.url === step.url) return;
      try {
        const host = new URL(step.url).hostname.replace(/^www\./, "");
        if (!job.site && /^https?:/.test(step.url) && !SEARCH_ENGINES.test(host)) { job.site = host; job.siteStart = step.url; }
      } catch {}
    }
    job.steps.push(entry);
    if (step.kind === "click") this.shot(job);
  }

  async shot(job) {
    if (job.phase !== "browsing" || Date.now() - (job.lastShot ?? 0) < 800 || job.shots >= 60) return;
    job.lastShot = Date.now();
    try {
      const image = (await job.view.webContents.capturePage()).resize({ width: 900 });
      job.shots += 1;
      const file = path.join(job.dir, "steps", `${pad(job.shots)}.png`);
      fs.writeFileSync(file, image.toPNG());
      job.steps.push({ at: Date.now(), kind: "picture", file: path.basename(file), url: job.view.webContents.getURL() });
    } catch {}
  }

  // --- downloading, out of sight ---

  downloading(item, wc) {
    const job = (wc && this.jobFor(wc)) ?? [...this.jobs.values()].find((j) => j.phase === "browsing" || j.phase === "downloading");
    if (!job) { item.cancel(); return; }
    const folder = path.join(job.dir, "download");
    fs.mkdirSync(folder, { recursive: true });
    item.setSavePath(path.join(folder, safe(item.getFilename()) || "download"));
    job.items.add(item);
    job.steps.push({ at: Date.now(), kind: "download", url: item.getURL(), name: item.getFilename(), size: item.getTotalBytes() });
    if (!job.window.isDestroyed()) job.window.hide();
    this.update(job, { phase: "downloading", message: `Downloading ${item.getFilename()}` });
    const progress = () => {
      let got = 0, total = 0;
      for (const i of job.items) { got += i.getReceivedBytes(); total += i.getTotalBytes(); }
      this.update(job, { progress: total ? got / total : null });
    };
    item.on("updated", progress);
    item.once("done", (_e, state) => {
      if (state !== "completed") {
        job.items.delete(item);
        if (!job.items.size && !job.window.isDestroyed()) { job.window.show(); this.update(job, { phase: "browsing", progress: null, message: `The download ${state === "cancelled" ? "was cancelled" : "stopped"}. Try again, or another link.` }); }
        return;
      }
      job.done = (job.done ?? 0) + 1;
      // Split archives come as several downloads: wait a moment for the next one before going on.
      clearTimeout(job.settle);
      job.settle = setTimeout(() => {
        if ([...job.items].every((i) => i.getState() === "completed")) this.afterDownload(job);
      }, 4000);
    });
  }

  askPassword(job, name) {
    this.update(job, { phase: "password", message: `${name} needs a password${job.site ? ` (from ${job.site})` : ""}` });
    return new Promise((resolve) => { job.answerPassword = resolve; });
  }

  password(id, value) {
    const job = this.jobs.get(id);
    if (!job?.answerPassword) return;
    const answer = job.answerPassword;
    job.answerPassword = null;
    this.update(job, { phase: "unpacking", message: "Trying that password…" });
    answer(value);
  }

  async afterDownload(job) {
    if (job.processing) return;
    job.processing = true;
    if (!job.window.isDestroyed()) job.window.destroy();
    this.releaseVpn(`job:${job.id}`);
    try {
      this.update(job, { phase: "unpacking", progress: null, message: "Unpacking…" });
      const site = job.site ?? "unknown";
      const saved = this.kv[`passwords:${site}`] ?? [];
      const { videos, passwords } = await unpackAll(path.join(job.dir, "download"), {
        passwords: saved, askPassword: (name) => this.askPassword(job, name), onStep: (message) => this.update(job, { message }),
      });
      if (passwords.length) { this.kv[`passwords:${site}`] = [...saved, ...passwords]; this.saveKv(); }
      if (!videos.length) throw new Error("The download has no video in it");
      this.update(job, { phase: "matching", message: "Working out what’s in it…" });
      const plan = await this.plan(job, videos);
      this.update(job, { phase: "uploading", progress: 0, message: "Uploading to your Proton Drive…" });
      const total = plan.reduce((sum, p) => sum + p.size, 0);
      let sent = 0;
      for (const part of plan) {
        await this.drive.upload(part.local, part.remote, (share) => this.update(job, { progress: (sent + share * part.size) / total }));
        sent += part.size;
      }
      await this.drive.writeText(`${plan.folder}/drowse.json`, JSON.stringify(this.sidecar(job), null, 2));
      await this.drive.refresh(plan.folder);
      this.learn(job).catch(() => {});
      fs.rmSync(path.join(job.dir, "download"), { recursive: true, force: true });
      this.finish(job, "done", plan.length === 1 ? "In your library" : `${plan.length} episodes in your library`);
      this.onLibraryChanged();
    } catch (error) {
      this.finish(job, "failed", error.message);
    }
  }

  finish(job, phase, message) {
    this.releaseVpn(`job:${job.id}`);
    this.update(job, { phase, message, progress: phase === "done" ? 1 : null });
  }

  sidecar(job) {
    const { tmdb, type, title, year, poster, overview } = job.card;
    return { tmdb, type, title, year, poster, overview, source: { site: job.site ?? null, added: new Date().toISOString() } };
  }

  // --- which file is which: the film is the biggest video; a show's files are matched to its episodes ---

  async plan(job, videos) {
    const { card } = job;
    const name = safe(`${card.title}${card.year ? ` (${card.year})` : ""}`);
    if (card.type !== "tv") {
      const film = videos.sort((a, b) => b.size - a.size)[0];
      const plan = [{ local: film.path, size: film.size, remote: `Movies/${name}/${name}${path.extname(film.path).toLowerCase()}` }];
      plan.folder = `Movies/${name}`;
      return plan;
    }
    const seasons = await this.search.episodes(card.tmdb).catch(() => []);
    const matches = new Map();
    for (const v of videos) {
      const base = path.basename(v.path);
      const m = base.match(/s(\d{1,2})[ ._-]?e(\d{1,3})/i) ?? base.match(/\b(\d{1,2})x(\d{2,3})\b/i) ?? base.match(/season\D{0,3}(\d{1,2}).*?ep(?:isode)?\D{0,3}(\d{1,3})/i);
      if (m) matches.set(v.path, { season: Number(m[1]), episode: Number(m[2]) });
    }
    const unknown = videos.filter((v) => !matches.has(v.path));
    if (unknown.length) {
      try {
        const answer = await this.ai.ask(
          "You match video file names to TV episodes. Answer JSON: {\"files\":[{\"name\":\"...\",\"season\":1,\"episode\":2}]}. Use null when you can't tell.",
          JSON.stringify({ show: card.title, seasons: seasons.map((s) => ({ season: s.number, episodes: s.episodes.length })),
            folders: unknown.map((v) => path.relative(path.join(job.dir, "download"), v.path)) }), { timeout: 240000 }); // a cold start loads the model first
        for (const f of answer.files ?? []) {
          const v = unknown.find((u) => path.relative(path.join(job.dir, "download"), u.path) === f.name || path.basename(u.path) === f.name);
          if (v && f.season && f.episode) matches.set(v.path, { season: f.season, episode: f.episode });
        }
      } catch {}
    }
    const plan = videos.map((v) => {
      const at = matches.get(v.path);
      const ext = path.extname(v.path).toLowerCase();
      const remote = at
        ? `TV Shows/${name}/Season ${pad(at.season)}/${safe(card.title)} S${pad(at.season)}E${pad(at.episode)}${ext}`
        : `TV Shows/${name}/Extras/${safe(path.basename(v.path))}`;
      return { local: v.path, size: v.size, remote };
    });
    plan.folder = `TV Shows/${name}`;
    return plan;
  }

  // --- learning where things come from, so next time the browser starts there ---

  async learn(job) {
    if (!job.site) return;
    const query = normal([job.card.title, job.card.year].filter(Boolean).join(" "));
    let template = null;
    for (const step of job.steps.filter((s) => s.kind === "visit")) {
      try {
        const url = new URL(step.url);
        if (url.hostname.replace(/^www\./, "") !== job.site) continue;
        for (const [k, v] of url.searchParams) {
          if (v && normal(v) && (normal(v) === query || normal(v) === normal(job.card.title))) { url.searchParams.set(k, "{q}"); template = url.toString().replace("%7Bq%7D", "{q}"); }
        }
      } catch {}
    }
    const sources = this.kv.sources ?? [];
    let source = sources.find((s) => s.site === job.site);
    if (!source) { source = { site: job.site, uses: 0, kind: job.card.type }; sources.push(source); }
    Object.assign(source, { uses: source.uses + 1, last: Date.now(), start: job.siteStart ?? source.start, template: template ?? source.template ?? null });
    this.kv.sources = sources;
    fs.writeFileSync(path.join(job.dir, "steps.json"), JSON.stringify(job.steps, null, 1));
    this.saveKv();
    // The vision model looks at the pictures and steps, and writes down how the file was found.
    try {
      const pictures = walk(path.join(job.dir, "steps")).filter((f) => f.endsWith(".png")).slice(-6).map((f) => fs.readFileSync(f).toString("base64"));
      const steps = job.steps.filter((s) => s.kind !== "picture").slice(-40).map((s) => ({ kind: s.kind, url: s.url, text: s.text, typed: s.typed }));
      const notes = await this.ai.ask("You watch someone find a video file on a website. In two sentences, say where they found it and how. Answer JSON {\"how\":\"...\"}.",
        JSON.stringify({ looking_for: job.card.title, steps }), { images: pictures, timeout: 180000 });
      source.how = notes.how ?? source.how;
      this.saveKv();
    } catch {}
  }
}

module.exports = { Fetcher, safe };
