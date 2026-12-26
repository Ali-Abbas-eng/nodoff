// Your Netflix, without Netflix's suggestions: what you have watched, read from your viewing activity.
const { BrowserWindow } = require("electron");

const HOME_PATHS = /^\/(?:[a-z]{2}(?:-[a-z]{2})?\/)?(?:browse|latest|title\/|my-list|kids|$)/i;

// Runs inside netflix.com, signed in. Netflix's own page knows the address of its data service.
const READ_ACTIVITY = `(async () => {
  const models = window.netflix?.reactContext?.models;
  if (!models?.userInfo?.data?.membershipStatus || models.userInfo.data.membershipStatus === "ANONYMOUS") return { signedIn: false };
  const build = models.serverDefs?.data?.BUILD_IDENTIFIER;
  const guid = models.userInfo.data.guid;
  const items = [];
  for (let page = 0; page < 20 && build; page += 1) {
    const r = await fetch("/api/shakti/" + build + "/viewingactivity?pg=" + page + "&pgSize=100&guid=" + guid, { credentials: "same-origin" });
    if (!r.ok) break;
    const data = await r.json();
    items.push(...(data.viewedItems || []));
    if (!data.viewedItems || data.viewedItems.length < 100) break;
  }
  if (!items.length) {
    // The data service moved: read the page itself, which has titles but not how long you watched.
    for (const row of document.querySelectorAll(".retableRow, li.retableRow")) {
      const a = row.querySelector("a[href*='/title/']");
      if (a) items.push({ title: a.textContent.trim(), movieID: Number(a.href.match(/title\\/(\\d+)/)[1]), dateStr: row.querySelector(".date")?.textContent, bookmark: null });
    }
  }
  return { signedIn: true, items };
})()`;

const READ_ART = (ids) => `Promise.all(${JSON.stringify(ids)}.map(async (id) => {
  try {
    const r = await fetch("/nq/website/memberapi/release/metadata?movieid=" + id, { credentials: "same-origin" });
    const v = (await r.json()).video || {};
    const art = (v.boxart || []).concat(v.artwork || [], v.storyart || []);
    return [id, { art: art[0]?.url || "", synopsis: v.synopsis || "", year: v.year || null, type: v.type || "" }];
  } catch { return [id, null]; }
}))`;

// One card per show or film, newest first. A title counts once you watched a minute of it.
function group(items) {
  const shows = new Map();
  for (const item of items) {
    if (item.bookmark != null && item.bookmark < 60) continue;
    const isEpisode = Boolean(item.series);
    const id = String(isEpisode ? item.series : item.movieID);
    if (shows.has(id)) continue; // the list is newest first
    shows.set(id, {
      id, kind: isEpisode ? "show" : "movie",
      title: isEpisode ? item.seriesTitle || item.title.split(":")[0] : item.title,
      episode: isEpisode ? [item.seasonDescriptor, item.episodeTitle || item.videoTitle].filter(Boolean).join(": ") : "",
      watchId: String(item.movieID), watched: item.date || null, dateStr: item.dateStr || "",
      bookmark: item.bookmark ?? null, duration: item.duration ?? null,
    });
  }
  return [...shows.values()];
}

async function readHistory(session, cache) {
  const win = new BrowserWindow({ show: false, webPreferences: { session, contextIsolation: true, sandbox: true } });
  try {
    await win.loadURL("https://www.netflix.com/viewingactivity");
    const result = await win.webContents.executeJavaScript(READ_ACTIVITY);
    if (!result.signedIn) return { signedIn: false, titles: [] };
    const titles = group(result.items);
    const missing = titles.map((t) => t.id).filter((id) => !cache[id]);
    for (let i = 0; i < missing.length; i += 20) {
      for (const [id, info] of await win.webContents.executeJavaScript(READ_ART(missing.slice(i, i + 20)))) if (info) cache[id] = info;
    }
    return { signedIn: true, titles: titles.map((t) => ({ ...t, ...(cache[t.id] || {}) })), at: Date.now() };
  } finally {
    win.destroy();
  }
}

// Netflix's own home and title pages are mostly suggestions. Inside Drowse they lead to your list instead.
function guard(view, onHome) {
  const check = (event, url) => {
    let u;
    try { u = new URL(url); } catch { return; }
    if (!u.hostname.endsWith("netflix.com") || !HOME_PATHS.test(u.pathname)) return;
    if (/^\/(?:[a-z]{2}(?:-[a-z]{2})?\/)?$/i.test(u.pathname) && !view.__signedIn) return; // the sign-in page lives at /
    event?.preventDefault?.();
    onHome();
  };
  view.webContents.on("will-navigate", (e, url) => check(e, url));
  view.webContents.on("did-navigate-in-page", (_e, url) => check(null, url));
  view.webContents.on("did-navigate", (_e, url) => check(null, url));
  // After a film, Netflix fills the screen with more films; search adds rows of related titles.
  view.webContents.on("dom-ready", () => view.webContents.insertCSS(`
    [data-uia*="postplay"]:not([data-uia*="next-episode"]), .postplay-still-container, .WatchNext-still-container,
    .search-page .suggestions, [data-uia="search-suggestions"], .billboard-row { display: none !important; }`).catch(() => {}));
}

module.exports = { readHistory, guard, group };
