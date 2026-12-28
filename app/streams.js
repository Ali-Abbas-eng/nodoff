// Streams found in the download browser. When a film or an episode plays there, Drowse can take its stream
// and play it in its own player, through Proton VPN, with sleep mode, resume and the rest, as it does Netflix.
// The stream is kept with your library, so the next search finds it, and a button downloads it in the
// background into your Proton Drive Library: one video file plus a small playlist that points into it.
// Drowse never takes a protected stream: nothing that uses DRM, and no encrypted HLS.
const crypto = require("node:crypto");
const fs = require("node:fs");
const path = require("node:path");

const HLS_TYPE = /mpegurl/i;
const FILE_TYPE = /^video\/(mp4|webm)\b/i;
const MIN_FILM = 5 * 60; // seconds: anything shorter is an advert or a trailer
const MIN_FILE = 30e6; // bytes, for a plain video file whose length isn't known
const PARALLEL = 4; // segments downloaded at once

const safe = (name) => String(name).replace(/[<>:"/\\|?*\x00-\x1f]+/g, " ").replace(/\s+/g, " ").trim().replace(/[. ]+$/, "");
const pad = (n) => String(n).padStart(2, "0");
const b64 = (text) => Buffer.from(text).toString("base64url");
const unb64 = (text) => Buffer.from(text, "base64url").toString();

// --- HLS playlists ---

function attributes(text) {
  const out = {};
  for (const m of text.matchAll(/([A-Z0-9-]+)=("([^"]*)"|[^,]*)/g)) out[m[1]] = m[3] ?? m[2];
  return out;
}

function byteRange(text, next) {
  const [length, at] = text.split("@");
  return { length: Number(length), start: at === undefined ? next : Number(at) };
}

function parsePlaylist(text, base) {
  const p = { master: false, variants: [], audio: {}, segments: [], map: null, encrypted: false, ended: false, duration: 0 };
  let variant = null;
  let next = {};
  let rangeEnd = 0; // a byte range without "@" carries on from the last one
  for (const raw of text.split(/\r?\n/)) {
    const line = raw.trim();
    if (!line) continue;
    const value = line.slice(line.indexOf(":") + 1);
    if (line.startsWith("#EXT-X-STREAM-INF:")) {
      const a = attributes(value);
      p.master = true;
      variant = { bandwidth: Number(a.BANDWIDTH) || 0, codecs: a.CODECS ?? "", audio: a.AUDIO ?? null, resolution: a.RESOLUTION ?? "" };
    } else if (line.startsWith("#EXT-X-MEDIA:")) {
      const a = attributes(value);
      if (a.TYPE === "AUDIO" && a.URI) (p.audio[a["GROUP-ID"]] ??= []).push({ url: new URL(a.URI, base).href, default: a.DEFAULT === "YES" });
    } else if (line.startsWith("#EXT-X-KEY:") || line.startsWith("#EXT-X-SESSION-KEY:")) {
      if ((attributes(value).METHOD ?? "NONE") !== "NONE") p.encrypted = true;
    } else if (line.startsWith("#EXT-X-MAP:")) {
      const a = attributes(value);
      p.map = { url: new URL(a.URI, base).href, range: a.BYTERANGE ? byteRange(a.BYTERANGE, 0) : null };
    } else if (line.startsWith("#EXTINF:")) {
      next.duration = parseFloat(value) || 0;
    } else if (line.startsWith("#EXT-X-BYTERANGE:")) {
      next.range = byteRange(value, rangeEnd);
      rangeEnd = next.range.start + next.range.length;
    } else if (line === "#EXT-X-DISCONTINUITY") {
      next.discontinuity = true;
    } else if (line === "#EXT-X-ENDLIST") {
      p.ended = true;
    } else if (!line.startsWith("#")) {
      const url = new URL(line, base).href;
      if (variant) { p.variants.push({ ...variant, url }); variant = null; continue; }
      p.segments.push({ url, duration: next.duration ?? 0, range: next.range ?? null, discontinuity: Boolean(next.discontinuity) });
      p.duration += next.duration ?? 0;
      next = {};
    }
  }
  return p;
}

// Every address in a playlist, made absolute and passed through `to`: the lines that name files, and URI="…".
function rewritePlaylist(text, base, to) {
  return text.split(/\r?\n/).map((line) => {
    const t = line.trim();
    if (!t) return line;
    if (!t.startsWith("#")) return to(new URL(t, base).href);
    return line.replace(/URI="([^"]+)"/g, (_all, uri) => `URI="${to(new URL(uri, base).href)}"`);
  }).join("\n");
}

// A downloaded stream's own playlist: every segment is a byte range of one file, so seeking works.
function rangePlaylist({ segments, file, map }) {
  const longest = Math.max(1, ...segments.map((s) => Math.ceil(s.duration)));
  const lines = ["#EXTM3U", `#EXT-X-VERSION:${map ? 6 : 4}`, `#EXT-X-TARGETDURATION:${longest}`, "#EXT-X-PLAYLIST-TYPE:VOD", "#EXT-X-MEDIA-SEQUENCE:0"];
  if (map) lines.push(`#EXT-X-MAP:URI="${file}",BYTERANGE="${map.length}@${map.start}"`);
  for (const s of segments) {
    if (s.discontinuity) lines.push("#EXT-X-DISCONTINUITY");
    lines.push(`#EXTINF:${s.duration.toFixed(3)},`, `#EXT-X-BYTERANGE:${s.length}@${s.start}`, file);
  }
  lines.push("#EXT-X-ENDLIST");
  return lines.join("\n") + "\n";
}

function masterPlaylist({ video, audio, bandwidth, codecs }) {
  const codec = codecs ? `,CODECS="${codecs}"` : "";
  return ["#EXTM3U", "#EXT-X-VERSION:6",
    `#EXT-X-MEDIA:TYPE=AUDIO,GROUP-ID="audio",NAME="Audio",DEFAULT=YES,AUTOSELECT=YES,URI="${audio}"`,
    `#EXT-X-STREAM-INF:BANDWIDTH=${bandwidth || 1}${codec},AUDIO="audio"`, video, ""].join("\n");
}

function bestVariant(variants) {
  return [...variants].sort((a, b) => b.bandwidth - a.bandwidth)[0];
}

// Which episode a page is about, from its title or address: "S01E02", "1x02", "season 1 episode 2".
function guessEpisode(text) {
  const m = /\bs(\d{1,2})\s*[._-]?\s*e(\d{1,3})\b/i.exec(text) ?? /season[\s._-]*(\d{1,2})\D{1,20}?episode[\s._-]*(\d{1,3})/i.exec(text)
    ?? /\b(\d{1,2})x(\d{2,3})\b/.exec(text);
  return m ? { season: Number(m[1]), episode: Number(m[2]) } : null;
}

const episodeOf = (name) => {
  const m = /S(\d{1,2})E(\d{1,3})/i.exec(name);
  return m ? Number(m[1]) * 1000 + Number(m[2]) : 1e9; // extras last
};

class Streams {
  constructor({ data, fetcher, drive, ui, onLibraryChanged }) {
    Object.assign(this, { data, fetcher, drive, ui, onLibraryChanged });
    this.session = fetcher.session;
    this.requests = new Map(); // request id -> the Referer and Origin it was sent with
    this.idle = new Map(); // playback VPN use -> timer that lets go of it
    this.queue = Promise.resolve(); // downloads run one at a time
    this.downloading = new Set();
    // Pages in the download browser get no permissions beyond full screen, and never DRM.
    this.session.setPermissionRequestHandler((wc, permission, done) => {
      if (permission === "mediaKeySystem") { const job = fetcher.jobFor(wc); if (job) job.drm = true; }
      done(["fullscreen", "clipboard-sanitized-write"].includes(permission));
    });
    this.session.webRequest.onSendHeaders((d) => {
      const h = d.requestHeaders ?? {};
      const referer = h.Referer ?? h.referer;
      if (referer) {
        this.requests.set(d.id, { referer, origin: h.Origin ?? h.origin ?? null });
        if (this.requests.size > 2000) this.requests.delete(this.requests.keys().next().value);
      }
    });
    this.session.webRequest.onResponseStarted((d) => this.seen(d));
  }

  get saved() { return (this.fetcher.kv.streams ??= []); }
  find(id) { return this.saved.find((s) => s.id === id); }

  // --- noticing streams while you browse ---

  seen(d) {
    const sent = this.requests.get(d.id);
    this.requests.delete(d.id);
    if (d.statusCode >= 400 || !/^https?:/.test(d.url)) return;
    const header = (name) => { const v = Object.entries(d.responseHeaders ?? {}).find(([k]) => k.toLowerCase() === name)?.[1]; return Array.isArray(v) ? v[0] : v; };
    const type = header("content-type") ?? "";
    let pathname = "";
    try { pathname = new URL(d.url).pathname; } catch { return; }
    const hls = /\.m3u8$/i.test(pathname) || HLS_TYPE.test(type);
    const file = !hls && (FILE_TYPE.test(type) || (/\.(mp4|webm)$/i.test(pathname) && d.resourceType === "media"));
    if (!hls && !file) return;
    const job = d.webContents ? this.fetcher.jobFor(d.webContents) : null;
    if (!job || job.phase !== "browsing") return;
    const total = Number(/\/(\d+)$/.exec(header("content-range") ?? "")?.[1] ?? header("content-length") ?? 0);
    job.streams ??= new Map();
    const known = job.streams.get(d.url);
    // Sites often only serve their video to their own pages. Chromium keeps the Referer out of the headers it shows, but
    // reports it with the request; failing that, the page itself.
    let page = null;
    try { page = job.view.webContents.getURL(); } catch {}
    const referer = sent?.referer || d.referrer || page || null;
    job.streams.set(d.url, { url: d.url, kind: hls ? "hls" : "file", referer, origin: sent?.origin ?? null, size: Math.max(total, known?.size ?? 0), at: Date.now() });
    if (!job.guess && job.card.type === "tv") {
      try { job.guess = guessEpisode(`${job.view.webContents.getTitle()} ${decodeURIComponent(job.view.webContents.getURL())}`); } catch {}
    }
    if (!known) this.fetcher.update(job, {});
  }

  async get(url, stream, extra = {}) {
    const headers = { ...extra };
    if (stream.referer) headers.Referer = stream.referer;
    if (stream.origin) headers.Origin = stream.origin;
    return this.session.fetch(url, { headers, signal: AbortSignal.timeout(60000) });
  }

  async text(url, stream) {
    const response = await this.get(url, stream);
    if (!response.ok) throw new Error(`${response.status}`);
    return { text: await response.text(), base: response.url || url };
  }

  // Of everything that played on the page, the film or the episode: the longest stream that isn't protected.
  async choose(job) {
    const found = [...(job.streams?.values() ?? [])].sort((a, b) => b.at - a.at);
    let best = null;
    let encrypted = false;
    for (const s of found.filter((f) => f.kind === "hls").slice(0, 12)) {
      try {
        let { text, base } = await this.text(s.url, s);
        let p = parsePlaylist(text, base);
        if (p.encrypted) { encrypted = true; continue; }
        const master = p.master;
        if (p.master) {
          if (!p.variants.length) continue;
          ({ text, base } = await this.text(bestVariant(p.variants).url, s));
          p = parsePlaylist(text, base);
          if (p.encrypted) { encrypted = true; continue; }
        }
        if (!p.ended || p.duration < MIN_FILM) continue; // live, or an advert
        // The same film at one quality is beaten by the list of all its qualities, so the download can take the best.
        const better = !best || p.duration > best.duration + 2 || (master && !best.master && p.duration >= best.duration - 2);
        if (better) best = { ...s, master, duration: Math.round(p.duration) };
      } catch {}
    }
    if (!best) {
      const file = found.filter((f) => f.kind === "file" && f.size >= MIN_FILE).sort((a, b) => b.size - a.size)[0];
      if (file) best = { ...file, duration: 0 };
    }
    if (best) return best;
    if (job.drm) throw new Error("This site protects its video (DRM), so Drowse can’t use it. Try another site.");
    if (encrypted) throw new Error("This stream is encrypted, so Drowse can’t use it. Try another site.");
    throw new Error("Start the film playing first, then click Watch in Drowse.");
  }

  // "Watch in Drowse": keep the stream with your library and play it.
  async watch(job, { season, episode } = {}) {
    const tv = job.card.type === "tv";
    if (tv && !(season > 0 && episode > 0)) throw new Error("Which episode is it? Fill in the season and episode.");
    this.fetcher.update(job, { message: "Checking the stream…" });
    const s = await this.choose(job);
    const { tmdb, type, title, year, poster, overview } = job.card;
    const entry = {
      id: crypto.randomBytes(6).toString("hex"), tmdb, type, card: { tmdb, type, title, year, poster, overview },
      season: tv ? season : null, episode: tv ? episode : null,
      kind: s.kind, url: s.url, referer: s.referer, origin: s.origin, duration: s.duration, size: s.size,
      page: job.view.webContents.getURL(), site: job.site ?? null, added: new Date().toISOString(),
    };
    this.fetcher.kv.streams = this.saved.filter((x) => !(x.tmdb === tmdb && x.type === type && x.season === entry.season && x.episode === entry.episode));
    this.saved.push(entry);
    this.fetcher.saveKv();
    this.fetcher.learn(job).catch(() => {});
    if (!job.window.isDestroyed()) job.window.destroy();
    this.fetcher.finish(job, "done", "Saved to your library as a stream");
    await this.onLibraryChanged();
    this.ui()?.send("play-stream", entry.id);
    return entry.id;
  }

  // --- in the library ---

  // Your Drive library with the saved streams added: to the film or show they belong to, or as their own entry.
  merge(titles) {
    const out = titles.map((t) => ({ ...t, files: [...t.files] }));
    for (const s of this.saved) {
      let entry = out.find((t) => t.meta?.tmdb === s.tmdb && (t.meta?.type ?? s.type) === s.type);
      const name = s.type === "tv" ? `${safe(s.card.title)} S${pad(s.season)}E${pad(s.episode)}` : s.card.title;
      if (entry?.files.some((f) => !f.stream && (s.type !== "tv" || episodeOf(f.name) === episodeOf(name)))) continue; // downloaded already
      if (!entry) {
        entry = { key: `stream:${s.type}:${s.tmdb}`, kind: s.type === "tv" ? "show" : "movie", title: s.card.title, meta: s.card, files: [] };
        out.unshift(entry);
      }
      entry.files.push({ path: `stream/${s.id}`, name, size: s.size || 0, modified: s.added, stream: true, page: s.page, site: s.site });
      if (s.type === "tv") entry.files.sort((a, b) => episodeOf(a.name) - episodeOf(b.name));
    }
    return out;
  }

  // --- playing: drowse://app/stream/<id>/play, and every address in its playlists rewritten to come back here ---

  async useVpnFor(tag, idleMs) {
    await this.fetcher.useVpn(tag);
    clearTimeout(this.idle.get(tag));
    this.idle.set(tag, setTimeout(() => { this.idle.delete(tag); this.fetcher.releaseVpn(tag); }, idleMs));
  }

  async serve(request, rest) {
    const [id, kind, token] = rest.split("/");
    const s = this.find(id);
    if (!s) return new Response("", { status: 404 });
    const target = kind === "play" ? s.url : kind === "u" && token ? unb64(token) : "";
    if (!/^https?:\/\//.test(target)) return new Response("", { status: 400 });
    try {
      await this.useVpnFor(`play:${id}`, 90000);
      const range = request.headers.get("range");
      const response = await this.get(target, s, range ? { Range: range } : {});
      if (!response.ok) return new Response("", { status: response.status });
      const type = response.headers.get("content-type") ?? "";
      if (/\.m3u8$/i.test(new URL(target).pathname) || HLS_TYPE.test(type)) {
        const text = rewritePlaylist(await response.text(), response.url || target, (url) => `drowse://app/stream/${id}/u/${b64(url)}`);
        return new Response(text, { headers: { "content-type": "application/vnd.apple.mpegurl", "cache-control": "no-store" } });
      }
      return response;
    } catch (error) {
      return new Response(String(error.message), { status: 502 });
    }
  }

  // --- downloading in the background, then into your Proton Drive Library ---

  download(id) {
    const s = this.find(id);
    if (!s || this.downloading.has(id)) return false;
    this.downloading.add(id);
    const job = { id: `stream-${id}`, key: `${s.type}:${s.tmdb}`, card: s.card, title: s.card.title, phase: "downloading", progress: 0, message: "Waiting for the download before it", steps: [], items: new Set() };
    this.fetcher.jobs.set(job.id, job);
    this.fetcher.update(job, {});
    this.queue = this.queue.then(() => this.save(s, job)).catch(() => {}).finally(() => this.downloading.delete(id));
    return true;
  }

  async save(s, job) {
    const dir = path.join(this.data, "fetch", job.id);
    const tag = `download:${s.id}`;
    try {
      this.fetcher.update(job, { message: "Downloading the stream…" });
      await this.fetcher.useVpn(tag);
      fs.mkdirSync(dir, { recursive: true });
      const clean = (text) => safe(text).replace(/[#%]+/g, ""); // the playlist names its file, so nothing that means something in an address
      const name = clean(`${s.card.title}${s.card.year ? ` (${s.card.year})` : ""}`);
      const stem = s.type === "tv" ? `${clean(s.card.title)} S${pad(s.season)}E${pad(s.episode)}` : name;
      const folder = s.type === "tv" ? `TV Shows/${name}` : `Movies/${name}`;
      const into = s.type === "tv" ? `${folder}/Season ${pad(s.season)}` : folder;
      const files = s.kind === "hls" ? await this.saveHls(s, dir, stem, job) : await this.saveFile(s, dir, stem, job);
      this.fetcher.update(job, { phase: "uploading", progress: 0, message: "Uploading to your Proton Drive…" });
      const total = files.reduce((sum, f) => sum + fs.statSync(path.join(dir, f)).size, 0) || 1;
      let sent = 0;
      for (const f of files) {
        const size = fs.statSync(path.join(dir, f)).size;
        await this.drive.upload(path.join(dir, f), `${into}/${f}`, (share) => this.fetcher.update(job, { progress: (sent + share * size) / total }));
        sent += size;
      }
      const { tmdb, type, title, year, poster, overview } = s.card;
      await this.drive.writeText(`${folder}/drowse.json`, JSON.stringify({ tmdb, type, title, year, poster, overview, source: { site: s.site, added: new Date().toISOString(), stream: true } }, null, 2));
      await this.drive.refresh(folder);
      this.fetcher.kv.streams = this.saved.filter((x) => x.id !== s.id);
      this.fetcher.saveKv();
      this.fetcher.update(job, { phase: "done", progress: 1, message: "Downloaded to your library" });
      await this.onLibraryChanged();
    } catch (error) {
      this.fetcher.update(job, { phase: "failed", progress: null, message: `The download stopped: ${error.message}` });
    } finally {
      this.fetcher.releaseVpn(tag);
      fs.rmSync(dir, { recursive: true, force: true });
    }
  }

  async saveFile(s, dir, stem, job) {
    const ext = /\.webm(\?|$)/i.test(s.url) ? ".webm" : ".mp4";
    const response = await this.get(s.url, s);
    if (!response.ok || !response.body) throw new Error(`the site answered ${response.status}`);
    const total = Number(response.headers.get("content-length")) || s.size || 0;
    const out = fs.createWriteStream(path.join(dir, stem + ext));
    let got = 0;
    const reader = response.body.getReader();
    for (;;) {
      const { done, value } = await reader.read();
      if (done) break;
      got += value.length;
      if (!out.write(value)) await new Promise((r) => out.once("drain", r));
      if (total) this.fetcher.update(job, { progress: got / total });
    }
    await new Promise((resolve, reject) => out.end((error) => (error ? reject(error) : resolve())));
    return [stem + ext];
  }

  async saveHls(s, dir, stem, job) {
    let { text, base } = await this.text(s.url, s);
    let top = parsePlaylist(text, base);
    let audio = null;
    let variant = null;
    if (top.master) {
      variant = bestVariant(top.variants);
      const group = variant.audio ? top.audio[variant.audio] : null;
      if (group?.length) audio = (group.find((a) => a.default) ?? group[0]).url;
      ({ text, base } = await this.text(variant.url, s));
      top = parsePlaylist(text, base);
    }
    const tracks = [{ playlist: top, name: audio ? "video" : null }];
    if (audio) {
      const a = await this.text(audio, s);
      tracks.push({ playlist: parsePlaylist(a.text, a.base), name: "audio" });
    }
    if (tracks.some((t) => t.playlist.encrypted)) throw new Error("the stream is encrypted");
    const count = tracks.reduce((sum, t) => sum + t.playlist.segments.length, 0);
    let done = 0;
    const files = [];
    for (const track of tracks) {
      const p = track.playlist;
      const first = p.segments[0]?.url ?? "";
      const ext = p.map ? ".mp4" : /\.aac(\?|$)/i.test(first) ? ".aac" : ".ts";
      const data = track.name ? `${stem}.${track.name}${ext}` : `${stem}${ext}`;
      const out = fs.openSync(path.join(dir, data), "w");
      let at = 0;
      let map = null;
      const fetchPart = async (part) => {
        for (let attempt = 1; ; attempt += 1) {
          try {
            const r = await this.get(part.url, s, part.range ? { Range: `bytes=${part.range.start}-${part.range.start + part.range.length - 1}` } : {});
            if (!r.ok) throw new Error(`the site answered ${r.status}`);
            return Buffer.from(await r.arrayBuffer());
          } catch (error) {
            if (attempt >= 4) throw error;
            await new Promise((r) => setTimeout(r, 1500 * attempt));
          }
        }
      };
      try {
        if (p.map) {
          const init = await fetchPart(p.map);
          fs.writeSync(out, init);
          map = { start: 0, length: init.length };
          at = init.length;
        }
        const written = [];
        // A few at a time, written in order.
        for (let i = 0; i < p.segments.length; i += PARALLEL) {
          const batch = p.segments.slice(i, i + PARALLEL);
          const parts = await Promise.all(batch.map(fetchPart));
          parts.forEach((buffer, k) => {
            fs.writeSync(out, buffer);
            written.push({ duration: batch[k].duration, discontinuity: batch[k].discontinuity, start: at, length: buffer.length });
            at += buffer.length;
          });
          done += batch.length;
          this.fetcher.update(job, { progress: done / count, message: `Downloading the stream: ${Math.round((done / count) * 100)}%` });
        }
        const list = track.name ? `${stem}.${track.name}.m3u8` : `${stem}.m3u8`;
        fs.writeFileSync(path.join(dir, list), rangePlaylist({ segments: written, file: data, map }));
        files.push(data, list);
      } finally {
        fs.closeSync(out);
      }
    }
    if (audio) {
      fs.writeFileSync(path.join(dir, `${stem}.m3u8`), masterPlaylist({ video: `${stem}.video.m3u8`, audio: `${stem}.audio.m3u8`, bandwidth: variant.bandwidth, codecs: variant.codecs }));
      files.push(`${stem}.m3u8`);
    }
    return files;
  }
}

module.exports = { Streams, parsePlaylist, rewritePlaylist, rangePlaylist, masterPlaylist, guessEpisode, bestVariant };
