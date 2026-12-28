// The Find it button on a search card, and what it turns into: a progress bar while the hidden browser
// downloads and Drowse unpacks and uploads, a password box when an archive needs one, then Play. The same
// browser can find a stream instead, which is saved to the library at once and downloaded later on request.
const fetchJobs = new Map(); // "type:tmdb" -> latest state from the app
const fetchSeen = new Set(); // finished downloads the library has been reread for

const PHASES = {
  browsing: "Play it or download it in the window that opened",
  downloading: "Downloading",
  password: "Needs a password",
  unpacking: "Unpacking",
  matching: "Sorting the files",
  uploading: "Uploading to Proton Drive",
  done: "In your library",
  failed: "Didn’t work",
};

function downloadButton(card) {
  const box = el("div", { class: "fetch", "data-fetch-key": `${card.type}:${card.tmdb}` });
  box.card = card;
  drawFetch(box);
  return box;
}

// For a title saved as streams: one button downloads them all, one after the other, in the background.
function streamDownloadControl(card, entry) {
  const box = downloadButton(card);
  box.streams = entry.files.filter((f) => f.stream).map((f) => f.path.slice(7));
  drawFetch(box);
  return box;
}

function drawFetch(box) {
  const card = box.card;
  const job = fetchJobs.get(box.dataset.fetchKey);
  const button = (label, onclick, quiet) => {
    const b = el("button", { class: `button${quiet ? " quiet" : ""}`, type: "button" }, label);
    b.onclick = onclick;
    return b;
  };
  const start = async () => {
    const vpn = await window.drowse.vpnStatus();
    if (!vpn.ready) { location.hash = "#downloads"; return; }
    if (!(await window.drowse.driveStatus()).ready) { location.hash = "#drive"; return; } // it has to have somewhere to go
    await window.drowse.fetchStart(card);
  };

  if (!job || job.phase === "failed") {
    box.replaceChildren(
      button(job ? "Try again" : box.streams ? "Download to your library" : "Find it", box.streams ? () => box.streams.forEach((id) => window.drowse.streamDownload(id)) : start),
      job ? el("small", { class: "soft fetch-note" }, job.message || PHASES.failed) : "",
    );
    return;
  }
  if (job.phase === "done") {
    const note = el("small", { class: "soft fetch-note" }, job.message);
    box.replaceChildren(note, button("Play", async () => {
      const mine = (t) => t.meta?.tmdb === card.tmdb && (t.meta?.type ?? card.type) === card.type;
      for (let tries = 0; tries < 3; tries += 1) {
        await loadLibrary();
        const entry = (library || []).find(mine);
        if (entry) { play(entry, entry.files[0]); return; }
        note.textContent = "Still arriving in your library…";
        await new Promise((r) => setTimeout(r, 1500));
      }
      note.textContent = "It’s uploaded, but your library doesn’t list it yet. Try again in a moment.";
    }));
    return;
  }
  if (job.phase === "password") {
    const form = el("form", { class: "fetch-password" });
    const input = el("input", { type: "password", placeholder: "Password", "aria-label": "Archive password", autocomplete: "off" });
    form.append(input, el("button", { class: "button", type: "submit" }, "Unlock"));
    form.onsubmit = (event) => { event.preventDefault(); if (input.value) window.drowse.fetchPassword(job.id, input.value); };
    box.replaceChildren(el("small", { class: "soft fetch-note" }, job.message), form);
    input.focus();
    return;
  }
  const share = typeof job.progress === "number" ? Math.max(0, Math.min(1, job.progress)) : null;
  const label = `${PHASES[job.phase] ?? job.phase}${share !== null ? ` · ${Math.round(share * 100)}%` : ""}`;
  const bar = el("div", { class: `fetch-bar${share === null ? " busy" : ""}`, role: "progressbar", "aria-label": label, "aria-valuemin": "0", "aria-valuemax": "100" });
  if (share !== null) bar.setAttribute("aria-valuenow", String(Math.round(share * 100)));
  bar.append(el("i", { style: share !== null ? `width:${(share * 100).toFixed(1)}%` : null }));
  const parts = [el("small", { class: "fetch-phase" }, label), bar];
  if (job.message && job.phase !== "downloading") parts.push(el("small", { class: "soft fetch-note" }, job.message));
  if (job.phase === "browsing") parts.push(button("Show the window", () => window.drowse.fetchStart(card), true));
  box.replaceChildren(...parts);
}

function fetchUpdated(list) {
  fetchJobs.clear();
  for (const job of list) fetchJobs.set(job.key, job);
  for (const box of document.querySelectorAll("[data-fetch-key]")) {
    const asking = fetchJobs.get(box.dataset.fetchKey)?.phase === "password";
    if (asking && box.querySelector(".fetch-password") && box.contains(document.activeElement)) continue; // don't wipe a password being typed
    drawFetch(box);
  }
  const fresh = list.filter((j) => j.phase === "done" && !fetchSeen.has(j.id));
  for (const j of fresh) fetchSeen.add(j.id);
  if (fresh.length) loadLibrary().then(() => typeof renderShelf === "function" && renderShelf());
}

// --- Settings: the Proton VPN file for the download browser ---

async function renderVpn() {
  const status = await window.drowse.vpnStatus();
  $("#vpn-state").textContent = status.ready
    ? `Ready${status.server ? `: ${status.server}` : ""}. Only the download browser uses it; nothing else on the PC does.`
    : "Not set up. Downloads stay off until you add a WireGuard file.";
  $("#vpn-forget").hidden = !status.ready;
}

document.addEventListener("DOMContentLoaded", () => {
  window.drowse.onFetchUpdate(fetchUpdated);
  window.drowse.fetchList().then(fetchUpdated);
  const file = $("#vpn-file");
  if (!file) return;
  file.onchange = async () => {
    const chosen = file.files[0];
    if (!chosen) return;
    const result = await window.drowse.vpnSave(await chosen.text());
    file.value = "";
    $("#vpn-error").textContent = result.ok ? "" : result.error;
    renderVpn();
  };
  $("#vpn-forget").onclick = async () => { await window.drowse.vpnForget(); renderVpn(); };
  renderVpn();
});
