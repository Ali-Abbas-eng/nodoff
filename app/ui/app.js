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
  const link = document.querySelector(`.side a[data-page="${page}"]`) ?? document.querySelector('.side a[data-page="overview"]');
  page = link.dataset.page;
  for (const a of document.querySelectorAll(".side a")) a.toggleAttribute("aria-current", a === link);
  link.setAttribute("aria-current", "page");
  for (const section of document.querySelectorAll(".page")) section.classList.toggle("active", section.id === page);
  if (link.dataset.view) await window.drowse.show(link.dataset.view);
  else if (link.dataset.embed) await window.drowse.show("settings", `${SERVICE}/?embedded#${link.dataset.embed}`);
  else { await window.drowse.show(null); renderShelf(); }
  sendBounds();
}

function watchCard(mark) {
  const youtube = mark.movie_id.startsWith("yt:");
  const url = youtube ? `https://www.youtube.com/watch?v=${mark.movie_id.slice(3)}` : `https://www.netflix.com/watch/${mark.movie_id}`;
  const card = el("button", { class: "card", type: "button" },
    el("div", { class: "art" }, youtube ? "YouTube" : "Netflix"),
    el("div", { class: "body" }, el("b", {}, mark.show || "Untitled"), el("small", {}, [mark.episode, `fell asleep at ${clock(mark.position)}`].filter(Boolean).join(" · "))));
  card.onclick = () => { location.hash = youtube ? "#youtube" : "#netflix"; window.drowse.show(youtube ? "youtube" : "netflix", url); };
  return card;
}

function renderShelf() {
  const shelf = $("#shelf");
  const marks = state?.bookmarks ?? [];
  const empty = (title, text) => el("div", { class: "empty" }, el("b", {}, title), text);
  const content = {
    continue: marks.length ? marks.map(watchCard) : [empty("Nothing to continue", "When you fall asleep watching something, it appears here, ready to pick up from where you dozed off.")],
    movies: [empty("Your Proton Drive library", "Movies from the Library folder on your Proton Drive will appear here.")],
    shows: [empty("Your Proton Drive library", "TV shows from the Library folder on your Proton Drive will appear here.")],
    netflix: [empty("Netflix", "Everything you've watched for at least a minute on Netflix will appear here, and nothing Netflix suggests.")],
    youtube: [empty("YouTube", "Videos you started and haven't finished will appear here.")],
  }[tab];
  shelf.replaceChildren(...content);
}

async function refresh() {
  state = (await window.drowse.read("/api/state")) ?? state;
  const live = state ?? {};
  const pill = $("#sleep-pill");
  const watching = live.enabled && ["watching", "checking", "undo", "blind"].includes(live.state);
  pill.replaceChildren(el("span", { class: `dot${live.enabled ? " on" : ""}` }),
    !state ? "Starting…" : !live.enabled ? "Sleep mode off" : watching ? "Sleep mode: watching" : `Sleep mode on, ${live.settings.night_start}–${live.settings.night_end}`);
  if ($("#overview").classList.contains("active")) renderShelf();
}

for (const button of document.querySelectorAll(".tabs button")) {
  button.onclick = () => {
    tab = button.dataset.tab;
    for (const b of document.querySelectorAll(".tabs button")) b.setAttribute("aria-selected", String(b === button));
    renderShelf();
  };
}
$("#sleep-pill").onclick = () => { location.hash = "#tonight"; };
window.drowse.onFullScreen((on) => { document.documentElement.classList.toggle("full", on); setTimeout(sendBounds, 50); });
addEventListener("hashchange", () => go(location.hash.slice(1)));
new ResizeObserver(sendBounds).observe($("#stage"));

(async () => {
  SERVICE = await window.drowse.serviceUrl();
  await go(location.hash.slice(1) || "overview");
  refresh();
  setInterval(refresh, 3000);
})();
