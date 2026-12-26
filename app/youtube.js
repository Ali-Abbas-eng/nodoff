// YouTube videos you started and didn't finish, read from your watch history.
const { BrowserWindow } = require("electron");

// Runs on youtube.com/feed/history. YouTube has two layouts for a video in a list; both are read.
const READ_HISTORY = `(() => {
  const data = window.ytInitialData;
  if (!data) return { signedIn: false, videos: [] };
  const text = (t) => t?.simpleText ?? t?.runs?.map((r) => r.text).join("") ?? t?.content ?? "";
  const findPercent = (node) => {
    let found = null;
    const walk = (n) => {
      if (!n || typeof n !== "object" || found !== null) return;
      if (typeof n.percentDurationWatched === "number") { found = n.percentDurationWatched; return; }
      if (typeof n.startPercent === "number") { found = n.startPercent; return; }
      for (const v of Object.values(n)) walk(v);
    };
    walk(node);
    return found;
  };
  const videos = [];
  const seen = new Set();
  const walk = (n) => {
    if (!n || typeof n !== "object") return;
    const old = n.videoRenderer;
    const lockup = n.lockupViewModel;
    if (old?.videoId && !seen.has(old.videoId)) {
      seen.add(old.videoId);
      videos.push({ id: old.videoId, title: text(old.title), channel: text(old.ownerText ?? old.longBylineText), percent: findPercent(old) });
    } else if (lockup?.contentId && lockup.contentType?.includes("VIDEO") && !seen.has(lockup.contentId)) {
      seen.add(lockup.contentId);
      const meta = lockup.metadata?.lockupMetadataViewModel;
      const rows = meta?.metadata?.contentMetadataViewModel?.metadataRows ?? [];
      videos.push({ id: lockup.contentId, title: text(meta?.title), channel: text(rows[0]?.metadataParts?.[0]?.text), percent: findPercent(lockup) });
    }
    for (const v of Object.values(n)) walk(v);
  };
  walk(data);
  const signedIn = Boolean(document.querySelector("ytd-topbar-menu-button-renderer #avatar-btn, button#avatar-btn")) || videos.length > 0;
  return { signedIn, videos };
})()`;

async function readUnfinished(session) {
  const win = new BrowserWindow({ show: false, webPreferences: { session, contextIsolation: true, sandbox: true } });
  try {
    await win.loadURL("https://www.youtube.com/feed/history");
    const result = await win.webContents.executeJavaScript(READ_HISTORY);
    const videos = result.videos
      .filter((v) => v.percent !== null && v.percent >= 1 && v.percent < 95)
      .map((v) => ({ ...v, art: `https://i.ytimg.com/vi/${v.id}/mqdefault.jpg` }));
    return { signedIn: result.signedIn, videos, at: Date.now() };
  } finally {
    win.destroy();
  }
}

module.exports = { readUnfinished, READ_HISTORY };
