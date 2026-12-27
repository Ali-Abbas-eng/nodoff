// The Drowse window: its own pages, and the sites and settings pages that the app lays over them.
const $ = (q) => document.querySelector(q);
const el = (tag, attrs = {}, ...kids) => {
  const node = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) if (v != null) node.setAttribute(k, v);
  node.append(...kids.flat().filter((k) => k != null));
  return node;
};
let SERVICE = "";
let tab = "continue";
let state = null;
let youtubeVideos = null; // null until read, false when signed out
let netflixTitles = null; // null until read; then the cards for your Netflix

function clock(seconds) {
  const s = Math.floor(seconds), h = Math.floor(s / 3600), m = Math.floor(s / 60) % 60;
  return h ? `${h}:${String(m).padStart(2, "0")}:${String(s % 60).padStart(2, "0")}` : `${m}:${String(s % 60).padStart(2, "0")}`;
}

// Where the sites and embedded pages go: the whole area right of the sidebar.
function sendBounds() {
  const r = $("#stage").getBoundingClientRect();
  window.drowse.bounds({ x: Math.round(r.left), y: Math.round(r.top), width: Math.round(r.width), height: Math.round(r.height) });
}

async function go(page) {
  page = page.replace(/-playing$/, "");
  if (page !== "player" && typeof stopPlayer === "function" && playing) stopPlayer();
  if (page === "player") {
    for (const section of document.querySelectorAll(".page")) section.classList.toggle("active", section.id === "player");
    await window.drowse.show(null);
    return;
  }
  const link = document.querySelector(`.side a[data-page="${page}"]`) ?? document.querySelector('.side a[data-page="overview"]');
  page = link.dataset.page;
  for (const a of document.querySelectorAll(".side a")) a.toggleAttribute("aria-current", a === link);
  link.setAttribute("aria-current", "page");
  for (const section of document.querySelectorAll(".page")) section.classList.toggle("active", section.id === page);
  if (link.dataset.view) await window.drowse.show(link.dataset.view);
  else if (link.dataset.embed) await window.drowse.show("settings", `${SERVICE}/?embedded#${link.dataset.embed}`);
  else { await window.drowse.show(null); renderShelf(); }
  if (page === "netflix") loadNetflix();
  if (page === "youtube") loadYoutube();
  if (page === "drive") renderDrive();
  if (page === "downloads") renderVpn();
  if (page === "find") { aiLine(); $("#fd-key").hidden = await window.drowse.hasTmdbKey(); $("#fd-form input").focus(); }
  sendBounds();
}

function watchCard(mark) {
  const youtube = mark.movie_id.startsWith("yt:");
  const url = youtube ? `https://www.youtube.com/watch?v=${mark.movie_id.slice(3)}` : `https://www.netflix.com/watch/${mark.movie_id}`;
  const card = el("button", { class: "card", type: "button" },
    el("div", { class: "art" }, youtube ? "YouTube" : "Netflix"),
    el("div", { class: "body" }, el("b", {}, mark.show || "Untitled"), el("small", {}, [mark.episode, `fell asleep at ${clock(mark.position)}`].filter(Boolean).join(" · "))));
  card.onclick = () => watch(youtube ? "youtube" : "netflix", url);
  return card;
}

function watch(site, url) {
  location.hash = `#${site}-playing`;
  for (const a of document.querySelectorAll(".side a")) a.toggleAttribute("aria-current", a.dataset.page === site);
  document.querySelector(`.side a[data-page="${site}"]`)?.setAttribute("aria-current", "page");
  window.drowse.show(site, url);
}

function netflixCard(t) {
  const card = el("button", { class: "card", type: "button" },
    el("div", { class: "art", style: t.art ? `background-image:url("${t.art}")` : null }, t.art ? "" : t.title),
    el("div", { class: "body" }, el("b", {}, t.title), el("small", {}, t.kind === "show" ? t.episode || "TV show" : [t.year, "Film"].filter(Boolean).join(" · "))));
  card.onclick = () => watch("netflix", `https://www.netflix.com/watch/${t.watchId}`);
  return card;
}

function netflixCards() {
  const empty = (title, text, action) => el("div", { class: "empty" }, el("b", {}, title), text, action);
  if (netflixTitles === null) return [empty("Reading your Netflix…", "This takes a few seconds the first time.")];
  if (netflixTitles === false) {
    const signIn = el("button", { class: "button", type: "button" }, "Sign in to Netflix");
    signIn.onclick = () => watch("netflix", "https://www.netflix.com/login");
    return [empty("Sign in to Netflix", "Sign in once, inside Drowse. Your password goes only to Netflix.", signIn)];
  }
  return netflixTitles.length ? netflixTitles.map(netflixCard) : [empty("Nothing watched yet", "Search for something to watch. Anything you watch for a minute appears here.")];
}

async function loadNetflix(fresh) {
  const result = await window.drowse.netflixHistory(fresh);
  netflixTitles = result.signedIn === false ? false : result.titles ?? [];
  $("#nf-shelf").replaceChildren(...netflixCards());
  if (tab === "netflix") renderShelf();
  if (result.refreshing) setTimeout(() => loadNetflix(true), 100);
}

function youtubeCards() {
  const empty = (title, text, action) => el("div", { class: "empty" }, el("b", {}, title), text, action);
  if (youtubeVideos === null) return [empty("Reading your YouTube…", "")];
  if (youtubeVideos === false) {
    const signIn = el("button", { class: "button", type: "button" }, "Sign in to YouTube");
    signIn.onclick = () => watch("youtube", "https://accounts.google.com/ServiceLogin?service=youtube&continue=https%3A%2F%2Fwww.youtube.com%2Ffeed%2Fhistory");
    return [empty("Sign in to YouTube", "Sign in once, inside Drowse, so it can see which videos you haven’t finished.", signIn)];
  }
  return youtubeVideos.length ? youtubeVideos.map((v) => {
    const card = el("button", { class: "card", type: "button" },
      el("div", { class: "art", style: `background-image:url("${v.art}")` }),
      el("div", { class: "body" }, el("b", {}, v.title), el("small", {}, `${v.channel} · ${Math.round(v.percent)}% watched`)));
    card.onclick = () => watch("youtube", `https://www.youtube.com/watch?v=${v.id}`);
    return card;
  }) : [empty("Nothing unfinished", "Videos you stop partway through appear here.")];
}

async function loadYoutube() {
  const result = await window.drowse.youtubeUnfinished();
  youtubeVideos = result.signedIn === false ? false : result.videos ?? [];
  $("#yt-shelf").replaceChildren(...youtubeCards());
  if (tab === "youtube") renderShelf();
}

function renderShelf() {
  const shelf = $("#shelf");
  const marks = state?.bookmarks ?? [];
  const empty = (title, text) => el("div", { class: "empty" }, el("b", {}, title), text);
  const content = {
    continue: marks.length ? marks.map(watchCard) : [empty("Nothing to continue", "When you fall asleep watching something, it appears here, ready to pick up from where you dozed off.")],
    movies: libraryCards("movie"),
    shows: libraryCards("show"),
    other: libraryCards("other"),
    netflix: netflixCards(),
    youtube: youtubeCards(),
  }[tab];
  shelf.replaceChildren(...content);
}

async function refresh() {
  state = (await window.drowse.read("/api/state")) ?? state;
  const live = state ?? {};
  const pill = $("#sleep-pill");
  const watching = live.active && ["watching", "checking", "undo", "blind"].includes(live.state);
  const clock = (iso) => (iso ? new Date(iso).toLocaleTimeString([], { hour: "numeric", minute: "2-digit" }) : "");
  pill.replaceChildren(el("span", { class: `dot${live.active ? " on" : ""}` }),
    !state ? "Starting…" : watching ? "Sleep mode: watching" : live.active ? `Sleep mode on until ${clock(live.ends)}`
      : live.tonight === "off" ? "Sleep mode off tonight" : live.scheduled ? `Sleep mode from ${clock(live.starts)}` : "Sleep mode off");
  if ($("#overview").classList.contains("active")) renderShelf();
}

for (const button of document.querySelectorAll(".tabs button")) {
  button.onclick = () => {
    tab = button.dataset.tab;
    if (tab === "netflix" && netflixTitles === null) loadNetflix();
    if (tab === "youtube" && youtubeVideos === null) loadYoutube();
    for (const b of document.querySelectorAll(".tabs button")) b.setAttribute("aria-selected", String(b === button));
    renderShelf();
  };
}
$("#sleep-pill").onclick = () => { location.hash = "#tonight"; };
window.drowse.onFullScreen((on) => { document.documentElement.classList.toggle("full", on); setTimeout(sendBounds, 50); });
$("#nf-search").onsubmit = (event) => {
  event.preventDefault();
  const q = new FormData(event.target).get("q").trim();
  if (q) watch("netflix", `https://www.netflix.com/search?q=${encodeURIComponent(q)}`);
};
$("#yt-search").onsubmit = (event) => {
  event.preventDefault();
  const q = new FormData(event.target).get("q").trim();
  if (q) watch("youtube", `https://www.youtube.com/results?search_query=${encodeURIComponent(q)}`);
};
window.drowse.onGo((page) => { location.hash = `#${page}`; go(page); loadNetflix(true); });
// A browser tab switched to the app: the same page goes on here.
window.drowse.onWatch((site, url) => watch(site, url));
// "#netflix-playing": the Netflix view is on screen; the sidebar still shows where you are.
addEventListener("hashchange", () => { if (!location.hash.endsWith("-playing")) go(location.hash.slice(1)); });
new ResizeObserver(sendBounds).observe($("#stage"));

// Starts once every script of the page has loaded.
addEventListener("DOMContentLoaded", async () => {
  SERVICE = await window.drowse.serviceUrl();
  await go(location.hash.slice(1) || "overview");
  const opened = await window.drowse.takeOpen();
  if (opened) watch(opened.site, opened.url);
  refresh();
  setInterval(refresh, 3000);
});
