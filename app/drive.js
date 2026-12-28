// Your Proton Drive library, through rclone: sign-in, the Library folder, streaming and uploads.
// rclone's settings file is encrypted; its password is kept by Windows for this user (safeStorage).
const { safeStorage } = require("electron");
const { spawn, spawnSync } = require("node:child_process");
const crypto = require("node:crypto");
const fs = require("node:fs");
const path = require("node:path");

const VIDEO = /\.(mp4|m4v|mkv|webm|mov|avi|wmv|mpg|mpeg|ts|m2ts|ogv|m3u8)$/i;
const TABS = { Movies: "movie", "TV Shows": "show", Other: "other" };
const REMOTE = process.env.DROWSE_TEST_REMOTE || "proton"; // tests point this at a plain folder

class Drive {
  constructor({ data, rclone, rcPort = 47616, servePort = 47617, serveRcPort = 47621 }) {
    this.serveRcPort = serveRcPort; // the video server's own control port, to refresh its folder listings
    this.data = data;
    this.rclone = rclone;
    this.rcPort = rcPort;
    this.servePort = servePort;
    this.config = path.join(data, "rclone", "rclone.conf");
    this.secretFile = path.join(data, "rclone", "secret.bin");
    this.rcAuth = crypto.randomBytes(18).toString("hex");
    this.processes = [];
  }

  // The password that encrypts rclone.conf, made once and kept by Windows.
  secret() {
    fs.mkdirSync(path.dirname(this.secretFile), { recursive: true });
    if (fs.existsSync(this.secretFile)) return safeStorage.decryptString(fs.readFileSync(this.secretFile));
    const secret = crypto.randomBytes(24).toString("base64url");
    fs.writeFileSync(this.secretFile, safeStorage.encryptString(secret));
    return secret;
  }

  env() {
    return { ...process.env, RCLONE_CONFIG: this.config, RCLONE_CONFIG_PASS: this.secret(), RCLONE_PASSWORD_COMMAND: "" };
  }

  // An encrypted settings file, made before any sign-in is written into it.
  prepare() {
    if (fs.existsSync(this.config)) return;
    fs.mkdirSync(path.dirname(this.config), { recursive: true });
    const env = { ...process.env, RCLONE_CONFIG: this.config, RCLONE_PASSWORD_CHANGE: "1" };
    spawnSync(this.rclone, ["config", "touch"], { env, windowsHide: true });
    const set = spawnSync(this.rclone, ["config", "encryption", "set", "--password-command", `cmd /c echo ${this.secret()}`], { env, windowsHide: true });
    if (set.status !== 0 || !fs.readFileSync(this.config, "utf8").includes("RCLONE_ENCRYPT")) {
      fs.rmSync(this.config, { force: true });
      throw new Error("Could not encrypt rclone's settings");
    }
  }

  start() {
    if (this.rcd || !fs.existsSync(this.rclone)) return;
    this.prepare();
    this.rcd = spawn(this.rclone, ["rcd", `--rc-addr=127.0.0.1:${this.rcPort}`, "--rc-user=drowse", `--rc-pass=${this.rcAuth}`,
      "--cache-dir", path.join(this.data, "rclone", "cache")], { env: this.env(), windowsHide: true, stdio: "ignore" });
    this.processes.push(this.rcd);
    this.rcd.on("exit", () => { this.rcd = null; });
  }

  stop() {
    for (const child of this.processes) child.kill();
    this.processes = [];
    this.rcd = this.server = null;
  }

  async rc(command, body = {}, port = this.rcPort) {
    for (let attempt = 0; attempt < 20; attempt += 1) {
      try {
        const response = await fetch(`http://127.0.0.1:${port}/${command}`, {
          method: "POST", body: JSON.stringify(body), signal: AbortSignal.timeout(120000),
          headers: { "Content-Type": "application/json", Authorization: "Basic " + Buffer.from(`drowse:${this.rcAuth}`).toString("base64") },
        });
        const answer = await response.json();
        if (!response.ok) throw new Error(answer.error || `rclone ${command} failed`);
        return answer;
      } catch (error) {
        if (!/fetch failed|ECONNREFUSED/.test(String(error.cause ?? error.message))) throw error;
        await new Promise((r) => setTimeout(r, 300)); // rclone is still starting
      }
    }
    throw new Error("rclone did not start");
  }

  async connected() {
    if (!fs.existsSync(this.rclone)) return { ready: false, reason: "rclone is missing" };
    this.start();
    const { remotes = [] } = await this.rc("config/listremotes");
    return { ready: remotes.includes(REMOTE) };
  }

  // Sign in. Proton asks for a 2FA code if you have one, and a mailbox password in two-password mode.
  async connect({ username, password, code, mailboxPassword }) {
    this.start();
    const parameters = { username, password };
    if (code) parameters["2fa"] = code;
    if (mailboxPassword) parameters.mailbox_password = mailboxPassword;
    const test = process.env.DROWSE_TEST_DRIVE; // tests only: a plain folder stands in for Proton Drive
    await this.rc("config/create", test
      ? { name: REMOTE, type: "alias", parameters: { remote: test } }
      : { name: REMOTE, type: "protondrive", parameters, opt: { obscure: true, nonInteractive: true } });
    try {
      await this.ensureLibrary();
    } catch (error) {
      await this.rc("config/delete", { name: REMOTE }).catch(() => {});
      throw new Error(/2fa|two.?factor/i.test(error.message) ? "Proton asked for a 2FA code. Enter the code from your authenticator app." : error.message);
    }
  }

  async disconnect() {
    await this.rc("config/delete", { name: REMOTE });
  }

  async ensureLibrary() {
    for (const tab of Object.keys(TABS)) await this.rc("operations/mkdir", { fs: `${REMOTE}:`, remote: `Library/${tab}` });
  }

  // Everything in Library, grouped as one entry per film, show or loose video.
  async library() {
    const { list = [] } = await this.rc("operations/list", { fs: `${REMOTE}:`, remote: "Library", opt: { recurse: true, filesOnly: false } });
    let files = list.filter((f) => !f.IsDir);
    // A downloaded stream is "Name.m3u8" with its files beside it ("Name.ts", "Name.audio.m3u8"…): only the
    // playlist counts as the video, and it carries their size.
    const stems = new Set(files.filter((f) => /\.m3u8$/i.test(f.Path)).map((f) => f.Path.replace(/\.m3u8$/i, "")));
    const owner = (f) => [...stems].sort((a, b) => a.length - b.length).find((stem) => f.Path !== `${stem}.m3u8` && f.Path.startsWith(`${stem}.`));
    const sizes = new Map();
    files = files.filter((f) => {
      const stem = owner(f);
      if (!stem) return true;
      sizes.set(stem, (sizes.get(stem) ?? 0) + f.Size);
      return false;
    });
    for (const f of files) if (sizes.has(f.Path.replace(/\.m3u8$/i, ""))) f.Size += sizes.get(f.Path.replace(/\.m3u8$/i, ""));
    const titles = new Map();
    const sidecars = new Map();
    for (const file of files) {
      file.Path = file.Path.replace(/^Library\//, ""); // the remote-control API includes the folder, the command line doesn't
      const parts = file.Path.split("/");
      const tab = parts[0];
      if (!(tab in TABS)) continue;
      const folder = parts.length > 2 ? parts.slice(0, 2).join("/") : file.Path; // a title's own folder, or the file itself
      if (file.Name === "drowse.json") { sidecars.set(folder, file.Path); continue; }
      if (!VIDEO.test(file.Name)) continue;
      const entry = titles.get(folder) ?? { key: folder, kind: TABS[tab], title: parts.length > 2 ? parts[1] : file.Name.replace(VIDEO, ""), files: [] };
      entry.files.push({ path: file.Path, name: file.Name, size: file.Size, modified: file.ModTime });
      titles.set(folder, entry);
    }
    for (const [folder, sidecar] of sidecars) {
      const entry = titles.get(folder);
      if (entry) entry.meta = await this.readText(`Library/${sidecar}`).then(JSON.parse).catch(() => null);
    }
    const extra = (f) => (/\/Extras\//.test(f.path) ? 1 : 0); // episodes first, unmatched files last
    for (const entry of titles.values()) entry.files.sort((a, b) => extra(a) - extra(b) || a.path.localeCompare(b.path, undefined, { numeric: true }));
    return [...titles.values()].sort((a, b) => (b.files.at(-1)?.modified ?? "").localeCompare(a.files.at(-1)?.modified ?? ""));
  }

  async readText(remotePath) {
    await this.serve();
    const response = await fetch(this.url(remotePath.replace(/^Library\//, "")));
    if (!response.ok) throw new Error(`read ${response.status}`);
    return response.text();
  }

  // Streaming: rclone reads only the parts the player asks for, and keeps them in its cache.
  async serve() {
    if (this.server) return;
    this.server = spawn(this.rclone, ["serve", "http", `${REMOTE}:Library`, `--addr=127.0.0.1:${this.servePort}`,
      "--vfs-cache-mode=full", "--vfs-read-chunk-size=16M", "--vfs-cache-max-size=20G", "--buffer-size=32M",
      "--cache-dir", path.join(this.data, "rclone", "cache"), "--read-only",
      "--rc", `--rc-addr=127.0.0.1:${this.serveRcPort}`, "--rc-user=drowse", `--rc-pass=${this.rcAuth}`], { env: this.env(), windowsHide: true, stdio: "ignore" });
    this.processes.push(this.server);
    this.server.on("exit", () => { this.server = null; });
    for (let i = 0; i < 50; i += 1) {
      try { await fetch(`http://127.0.0.1:${this.servePort}/`, { method: "HEAD" }); return; } catch { await new Promise((r) => setTimeout(r, 200)); }
    }
  }

  url(libraryPath) {
    return `http://127.0.0.1:${this.servePort}/${libraryPath.split("/").map(encodeURIComponent).join("/")}`;
  }

  // Upload a local file into Library, reporting progress, as an rclone background job.
  async upload(localFile, libraryPath, onProgress) {
    const group = `up-${crypto.randomUUID()}`;
    const { jobid } = await this.rc("operations/copyfile", {
      srcFs: path.dirname(localFile), srcRemote: path.basename(localFile),
      dstFs: `${REMOTE}:`, dstRemote: `Library/${libraryPath}`, _async: true, _group: group,
    });
    for (;;) {
      await new Promise((r) => setTimeout(r, 1000));
      const job = await this.rc("job/status", { jobid });
      const stats = await this.rc("core/stats", { group }).catch(() => ({}));
      const size = fs.statSync(localFile).size;
      onProgress?.(job.finished ? 1 : Math.min(0.99, (stats.bytes ?? 0) / size));
      if (job.finished) {
        if (!job.success) throw new Error(job.error || "upload failed");
        return;
      }
    }
  }

  // The video server remembers folder listings for a few minutes; after an upload, make it look again.
  async refresh(folder) {
    if (!this.server) return; // not running: it will read everything fresh when it starts
    const tab = folder.split("/")[0];
    await this.rc("vfs/refresh", { dir: tab }, this.serveRcPort).catch(() => {});
    await this.rc("vfs/refresh", { dir: folder, recursive: "true" }, this.serveRcPort).catch(() => {});
  }

  async writeText(libraryPath, text) {
    const temp = path.join(this.data, "tmp", crypto.randomUUID());
    fs.mkdirSync(path.dirname(temp), { recursive: true });
    fs.writeFileSync(temp, text);
    try { await this.upload(temp, libraryPath); } finally { fs.rmSync(temp, { force: true }); }
  }
}

module.exports = { Drive, VIDEO, TABS };
