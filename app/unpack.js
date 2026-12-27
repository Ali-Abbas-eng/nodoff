// Unpacking downloads with 7-Zip: zip, 7z, rar, tar, gz, xz, bz2, zstd, iso, cab, split archives and more,
// archives inside archives, and passwords: the ones saved for that site first, then yours.
const { spawn } = require("node:child_process");
const fs = require("node:fs");
const path = require("node:path");
const { VIDEO } = require("./drive");

const ARCHIVE = /\.(zip|7z|rar|tar|gz|tgz|xz|txz|bz2|tbz2?|zst|tzst|lz|lzma|iso|cab|arj|wim|cpio|z|001|part0*1\.rar)$/i;
const SEVEN = [
  process.env.DROWSE_7Z,
  path.join(process.env.DROWSE_HOME || path.join(process.env.LOCALAPPDATA || ".", "Drowse"), "bin", "7-Zip", "7z.exe"), // the installer's own copy
  "C:\\Program Files\\7-Zip\\7z.exe", "C:\\Program Files (x86)\\7-Zip\\7z.exe",
].filter(Boolean);

function sevenZip() {
  return SEVEN.find((p) => fs.existsSync(p)) ?? null;
}

function run(args) {
  return new Promise((resolve) => {
    const child = spawn(sevenZip(), args, { windowsHide: true });
    let out = "";
    child.stdout.on("data", (d) => { out += d; });
    child.stderr.on("data", (d) => { out += d; });
    child.on("close", (code) => resolve({ code, out }));
    child.on("error", (error) => resolve({ code: -1, out: error.message }));
  });
}

const isArchive = (file) => ARCHIVE.test(file) && !/\.part(?!0*1\.rar)\d+\.rar$/i.test(file) && !/\.(?!001)\d{3}$/.test(file);

function walk(dir) {
  const out = [];
  for (const entry of fs.readdirSync(dir, { withFileTypes: true })) {
    const full = path.join(dir, entry.name);
    if (entry.isDirectory()) out.push(...walk(full));
    else out.push(full);
  }
  return out;
}

// Which password opens it. "" means it has none. null: none of them did.
async function findPassword(file, passwords) {
  for (const password of ["", ...passwords]) {
    const { code, out } = await run(["t", `-p${password}`, "-y", file]);
    if (code === 0) return password;
    if (!/wrong password|can not open encrypted|data error in encrypted/i.test(out) && code !== 2) throw new Error(`7-Zip could not read ${path.basename(file)}`);
  }
  return null;
}

// Unpack everything under `dir` until only non-archives are left. askPassword(fileName) returns a password or null.
async function unpackAll(dir, { passwords, askPassword, onStep }) {
  if (!sevenZip()) throw new Error("7-Zip is needed to unpack this. Install it from 7-zip.org.");
  const used = [];
  for (let depth = 0; depth < 4; depth += 1) {
    const archives = walk(dir).filter(isArchive);
    if (!archives.length) break;
    for (const archive of archives) {
      onStep?.(`Unpacking ${path.basename(archive)}`);
      let password = await findPassword(archive, [...passwords, ...used]);
      while (password === null) {
        const typed = await askPassword(path.basename(archive));
        if (typed === null) throw new Error("No password, so it can’t be unpacked");
        password = (await findPassword(archive, [typed])) === null ? null : typed;
      }
      const out = path.join(path.dirname(archive), `${path.basename(archive)}.unpacked`);
      const { code, out: log } = await run(["x", `-p${password}`, "-y", `-o${out}`, archive]);
      if (code !== 0 && code !== 1) throw new Error(`7-Zip could not unpack ${path.basename(archive)}: ${log.split("\n").filter(Boolean).slice(-2).join(" ")}`);
      if (password && !passwords.includes(password) && !used.includes(password)) used.push(password);
      // The archive and its other volumes are no longer needed.
      const stem = path.basename(archive).replace(/(\.part0*1)?\.rar$|\.001$/i, "");
      for (const f of fs.readdirSync(path.dirname(archive))) {
        const full = path.join(path.dirname(archive), f);
        if (full === archive || (f.startsWith(stem) && /\.(part\d+\.rar|r\d\d|\d{3})$/i.test(f))) fs.rmSync(full, { force: true });
      }
    }
  }
  const videos = walk(dir).filter((f) => VIDEO.test(f)).map((f) => ({ path: f, size: fs.statSync(f).size }));
  // "Sample" clips sit next to the real thing.
  const biggest = Math.max(0, ...videos.map((v) => v.size));
  return { videos: videos.filter((v) => !(/sample/i.test(path.basename(v.path)) && v.size < biggest / 5)), passwords: used };
}

module.exports = { unpackAll, isArchive, sevenZip, walk };
