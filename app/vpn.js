// Proton VPN for the download browser only: a WireGuard file from your Proton account, run by wireproxy,
// which offers it to that browser as a local SOCKS5 proxy. Nothing else on the PC goes through it.
const { safeStorage } = require("electron");
const { spawn } = require("node:child_process");
const fs = require("node:fs");
const path = require("node:path");

const SOCKS = 47619;
const HEALTH = 47620;
const DEAD = "socks5://127.0.0.1:9"; // where traffic goes when the tunnel is down: nowhere

class VPN {
  constructor({ data }) {
    this.dir = path.join(data, "vpn");
    this.exe = process.env.DROWSE_WIREPROXY || path.join(data, "bin", "wireproxy.exe");
    this.child = null;
    this.sessions = new Set();
  }

  file() { return path.join(this.dir, "proton.conf.bin"); }
  configured() { return fs.existsSync(this.file()); }

  // Keep the WireGuard file encrypted with Windows' key for this user; it holds a private key.
  save(text) {
    if (!/\[Interface\][\s\S]*PrivateKey[\s\S]*\[Peer\][\s\S]*Endpoint/i.test(text)) throw new Error("That isn't a WireGuard file. Download one from account.protonvpn.com, under Downloads, WireGuard configuration.");
    fs.mkdirSync(this.dir, { recursive: true });
    fs.writeFileSync(this.file(), safeStorage.encryptString(text));
    const server = text.match(/^#\s*(.+)$/m)?.[1] ?? text.match(/Endpoint\s*=\s*([^\s:]+)/i)?.[1] ?? "";
    fs.writeFileSync(path.join(this.dir, "server.txt"), server.trim());
  }

  server() {
    try { return fs.readFileSync(path.join(this.dir, "server.txt"), "utf8"); } catch { return ""; }
  }

  forget() {
    this.stop();
    fs.rmSync(this.dir, { recursive: true, force: true });
  }

  async healthy() {
    try { return (await fetch(`http://127.0.0.1:${HEALTH}/readyz`, { signal: AbortSignal.timeout(1500) })).ok; } catch { return false; }
  }

  // Start the tunnel and point the session at it. Until it is up, and whenever it drops, the session goes nowhere.
  async attach(session) {
    await session.setProxy({ proxyRules: DEAD });
    this.sessions.add(session);
    // Only for Drowse's own tests against local fake sites: both switches must be set.
    if (process.env.DROWSE_TEST && process.env.DROWSE_TEST_NO_VPN) { await session.setProxy({ mode: "direct" }); return; }
    if (!this.configured()) throw new Error("Add your Proton VPN WireGuard file first");
    if (!fs.existsSync(this.exe)) throw new Error("wireproxy is missing");
    if (!this.child) {
      // wireproxy reads the files once at start; they are deleted as soon as it is up.
      const wg = path.join(this.dir, "run-wg.conf");
      const own = path.join(this.dir, "run-wireproxy.conf");
      fs.writeFileSync(wg, safeStorage.decryptString(fs.readFileSync(this.file())), { mode: 0o600 });
      fs.writeFileSync(own, `WGConfig = ${wg}\n\n[Socks5]\nBindAddress = 127.0.0.1:${SOCKS}\n`, { mode: 0o600 });
      this.child = spawn(this.exe, ["-c", own, "-i", `127.0.0.1:${HEALTH}`], { windowsHide: true, stdio: "ignore" });
      this.child.on("exit", () => {
        this.child = null;
        for (const s of this.sessions) s.setProxy({ proxyRules: DEAD }).catch(() => {});
      });
      let up = false;
      for (let i = 0; i < 40 && !up; i += 1) {
        await new Promise((r) => setTimeout(r, 250));
        up = await this.healthy();
      }
      for (const f of [wg, own]) fs.rmSync(f, { force: true });
      if (!up) { this.stop(); throw new Error("Proton VPN did not connect. Try another server's WireGuard file."); }
    }
    await session.setProxy({ proxyRules: `socks5://127.0.0.1:${SOCKS}`, proxyBypassRules: "<-loopback>" });
    this.watch ??= setInterval(async () => {
      if (!(await this.healthy())) for (const s of this.sessions) s.setProxy({ proxyRules: DEAD }).catch(() => {});
    }, 5000);
  }

  detach(session) {
    this.sessions.delete(session);
    if (!this.sessions.size) this.stop();
  }

  stop() {
    clearInterval(this.watch);
    this.watch = null;
    this.child?.kill();
    this.child = null;
  }
}

module.exports = { VPN };
