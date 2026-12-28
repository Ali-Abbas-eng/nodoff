// Your Proton Drive library and Drowse's own player.
let library = null; // null until read; false when Proton Drive isn't connected
let playing = null; // { entry, file, page, base, userDecides }

async function loadLibrary() {
  const status = await window.drowse.driveStatus();
  if (!status.ready) { library = false; return; }
  const result = await window.drowse.driveLibrary();
  library = result.titles;
}

function libraryCards(kind) {
  const empty = (title, text, action) => el("div", { class: "empty" }, el("b", {}, title), text, action);
  if (library === null) { loadLibrary().then(renderShelf); return [empty("Reading your library…", "")]; }
  if (library === false) {
    const connect = el("button", { class: "button", type: "button" }, "Connect Proton Drive");
    connect.onclick = () => { location.hash = "#drive"; };
    return [empty("Connect your Proton Drive", "Drowse plays the videos in the Library folder of your Proton Drive.", connect)];
  }
  const titles = library.filter((t) => t.kind === kind);
  const where = { movie: "Library/Movies", show: "Library/TV Shows", other: "Library/Other" }[kind];
  if (!titles.length) return [empty("Nothing here yet", `Videos you put in ${where} on your Proton Drive appear here.`)];
  return titles.map((t) => {
    const poster = t.meta?.poster;
    const card = el("button", { class: "card", type: "button" },
      el("div", { class: `art${poster ? " poster-art" : ""}`, style: poster ? `background-image:url("${poster}")` : null }, poster ? "" : t.meta?.title || t.title),
      el("div", { class: "body" }, el("b", {}, t.meta?.title || t.title),
        el("small", {}, kind === "show" ? `${t.files.length} ${t.files.length === 1 ? "episode" : "episodes"}` : [t.meta?.year, sizeText(t.files[0]?.size)].filter(Boolean).join(" · "))));
    card.onclick = () => play(t, t.files[0]);
    return card;
  });
}

function sizeText(bytes) {
  if (!bytes) return "";
  return bytes > 1e9 ? `${(bytes / 1e9).toFixed(1)} GB` : `${Math.round(bytes / 1e6)} MB`;
}

// --- the player ---

async function play(entry, file, at) {
  const video = $("#pl-video");
  playing = { entry, file, page: crypto.randomUUID(), base: null, userDecides: false };
  location.hash = "#player";
  $("#pl-title").textContent = entry.meta?.title || entry.title;
  $("#pl-episode").textContent = entry.files.length > 1 ? file.name : "";
  $("#pl-offer").hidden = true;
  const list = $("#pl-episodes");
  list.replaceChildren(...(entry.files.length > 1 ? entry.files.map((f) => {
    const b = el("button", { type: "button", "aria-current": String(f === file) }, f.name.replace(/\.[^.]+$/, ""));
    b.onclick = () => play(entry, f);
    return el("li", {}, b);
  }) : []));
  streamControls(entry, file);
  video.src = await window.drowse.driveUrl(file.path);
  if (at) video.addEventListener("loadedmetadata", () => { video.currentTime = at; }, { once: true });
  video.play().catch(() => {});
}

// A saved stream: download it in the background, or find it again when its address has stopped working.
function streamControls(entry, file, broken = false) {
  const box = $("#pl-stream");
  if (!file.stream) { box.hidden = true; return; }
  const id = file.path.slice(7);
  const save = el("button", { class: "button", type: "button" }, "Download to your library");
  save.onclick = async () => {
    save.disabled = true;
    save.textContent = (await window.drowse.streamDownload(id)) ? "Downloading in the background…" : "Already downloading";
  };
  const again = el("button", { class: "button quiet", type: "button" }, "Find the stream again");
  again.onclick = () => window.drowse.fetchStart(entry.meta, file.page);
  const note = el("small", { class: "soft" }, broken
    ? "This stream stopped working: sites change their addresses. Open its page again and play it, then click Watch in Drowse."
    : `Streaming from ${file.site || "the site you found it on"}, through Proton VPN. Downloading keeps it for good.`);
  box.replaceChildren(note, broken ? again : save);
  box.hidden = false;
}

$("#pl-video").addEventListener("error", () => {
  if (playing?.file.stream) streamControls(playing.entry, playing.file, true);
});

window.drowse.onPlayStream(async (id) => {
  await loadLibrary();
  for (const entry of library || []) {
    const file = entry.files.find((f) => f.path === `stream/${id}`);
    if (file) { play(entry, file); return; }
  }
});

function stopPlayer() {
  const video = $("#pl-video");
  if (playing) report(true);
  video.pause();
  video.removeAttribute("src");
  video.load();
  playing = null;
}

// Tell sleep mode what plays, once a second, the same way the Netflix page does.
async function report(gone = false) {
  if (!playing) return;
  const video = $("#pl-video");
  const { entry, file } = playing;
  const state = gone ? null : {
    playing: !video.paused && !video.ended, movieId: `pd:${file.path}`.slice(0, 32), showId: `pd:${entry.key}`.slice(0, 32),
    position: video.currentTime || 0, duration: video.duration || 0,
    show: entry.meta?.title || entry.title, episode: entry.files.length > 1 ? file.name : "", named: true,
  };
  const reply = await window.drowse.report({ page: playing.page, state });
  if (!reply || gone || !playing) return;
  volume(video, reply.duck);
  offer(reply.resume);
}

// Lower the sound during a check; give it back after. If you change it meanwhile, yours stands.
function volume(video, factor) {
  const p = playing;
  if (p.base !== null && Math.abs(video.volume - p.base * (p.factor ?? 1)) > 0.015) { p.base = null; p.userDecides = true; }
  if (!factor) {
    if (p.base !== null) video.volume = p.base;
    p.base = null; p.factor = null; p.userDecides = false;
    return;
  }
  if (p.userDecides) return;
  if (p.base === null) p.base = video.volume;
  p.factor = factor;
  video.volume = p.base * factor;
}

function offer(resume) {
  const box = $("#pl-offer");
  if (!resume || !resume.movieId.startsWith("pd:")) { box.hidden = true; return; }
  if (resume.movieId === `pd:${playing.file.path}`.slice(0, 32)) {
    box.hidden = true;
    const video = $("#pl-video");
    if (Math.abs(video.currentTime - resume.position) > 15) video.currentTime = resume.position;
    window.drowse.resumed({ id: resume.id });
    return;
  }
  const file = playing.entry.files.find((f) => `pd:${f.path}`.slice(0, 32) === resume.movieId);
  if (!file) { box.hidden = true; return; }
  const go = el("button", { class: "button", type: "button" }, `Go back to where you fell asleep (${file.name.replace(/\.[^.]+$/, "")}, ${clock(resume.position)})`);
  go.onclick = () => play(playing.entry, file, resume.position);
  box.replaceChildren(go);
  box.hidden = false;
}

$("#pl-back").onclick = () => history.back();
setInterval(() => report(), 1000);
for (const name of ["play", "pause", "ended"]) $("#pl-video").addEventListener(name, () => report());

// --- the Proton Drive page ---

async function renderDrive() {
  const status = await window.drowse.driveStatus();
  $("#dr-form").hidden = status.ready;
  $("#dr-connected").hidden = !status.ready;
  if (status.reason) $("#dr-error").textContent = status.reason;
}

$("#dr-form").onsubmit = async (event) => {
  event.preventDefault();
  const form = event.target;
  const button = form.querySelector("button");
  button.disabled = true;
  button.textContent = "Connecting…";
  $("#dr-error").textContent = "";
  const answer = await window.drowse.driveConnect(Object.fromEntries(new FormData(form)));
  form.password.value = form.mailboxPassword.value = form.code.value = "";
  button.disabled = false;
  button.textContent = "Connect Proton Drive";
  if (!answer.ok) { $("#dr-error").textContent = answer.error; return; }
  library = null;
  renderDrive();
};
$("#dr-out").onclick = async () => { await window.drowse.driveDisconnect(); library = false; renderDrive(); };
