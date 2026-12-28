// The Search page: one box; results say where you can watch each one.
let lastQuery = "";

async function aiLine() {
  const line = $("#fd-ai");
  const status = await window.drowse.aiStatus();
  if (status.ready) { line.textContent = "The local AI helps work out what you mean, even from a description or a misspelling."; return; }
  if (status.downloading) {
    const { done, total } = status.downloading;
    line.textContent = `Downloading the local AI: ${Math.round((done / total) * 100)}% of ${(total / 1e9).toFixed(1)} GB. Search already works without it.`;
    setTimeout(aiLine, 2000);
    return;
  }
  if (status.reason === "not installed") { line.textContent = "The local AI isn’t installed, so search matches titles only."; return; }
  line.replaceChildren("Search matches titles. The local AI can also understand descriptions and misspellings. ");
  const get = el("button", { class: "link", type: "button" }, "Download it (about 6 GB, once)");
  get.onclick = async () => { await window.drowse.aiPull(); setTimeout(aiLine, 1000); };
  line.append(get);
}

function resultCard(card) {
  const where = el("div", { class: "where" });
  const button = (label, onclick, quiet) => {
    const b = el("button", { class: `button${quiet ? " quiet" : ""}`, type: "button" }, label);
    b.onclick = onclick;
    return b;
  };
  const entry = card.inLibrary ? (library || []).find((t) => t.key === card.inLibrary) : null;
  if (entry && entry.files.every((f) => f.stream)) {
    // Saved from the download browser, not downloaded yet.
    where.append(el("span", { class: "tag" }, "In your library, streaming"), button("Play", () => play(entry, entry.files[0])), streamDownloadControl(card, entry));
  } else if (card.inLibrary) {
    where.append(el("span", { class: "tag" }, "In your library"), button("Play", () => {
      if (entry) play(entry, entry.files[0]);
    }));
  } else if (card.watchedOnNetflix) {
    where.append(el("span", { class: "tag" }, "You’ve watched this on Netflix"), button("Continue on Netflix", () => watch("netflix", `https://www.netflix.com/watch/${card.watchedOnNetflix}`)));
  } else if (card.onNetflix) {
    where.append(el("span", { class: "tag" }, "On Netflix"), button("Watch on Netflix", () => watch("netflix", `https://www.netflix.com/search?q=${encodeURIComponent(card.title)}`)));
  } else {
    where.append(el("span", { class: "tag" }, "Not in your library"), downloadControl(card));
  }
  return el("article", { class: "result", "data-key": `${card.type}:${card.tmdb}` },
    el("div", { class: "art", style: card.poster ? `background-image:url("${card.poster}")` : null }, card.poster ? "" : card.title),
    el("div", { class: "body" }, el("b", {}, card.title), el("small", { class: "soft" }, [card.year, card.type === "tv" ? "TV show" : "Film"].filter(Boolean).join(" · ")),
      el("p", {}, card.overview), where));
}

// Filled in by the download feature; until then, a plain note.
function downloadControl(card) {
  return typeof downloadButton === "function" ? downloadButton(card) : el("span", { class: "soft" }, "Not available to stream");
}

async function find(query) {
  lastQuery = query;
  const box = $("#fd-results");
  box.replaceChildren(el("div", { class: "empty" }, el("b", {}, "Searching…"), ""));
  if (library === null) await loadLibrary().catch(() => {});
  const answer = await window.drowse.search(query);
  if (query !== lastQuery) return;
  $("#fd-key").hidden = !answer.needsKey;
  if (!answer.ok) { box.replaceChildren(el("div", { class: "empty" }, el("b", {}, answer.needsKey ? "Add your TMDB key to search" : "Search didn’t work"), answer.needsKey ? "" : answer.error)); return; }
  box.replaceChildren(...(answer.cards.length ? answer.cards.map(resultCard) : [el("div", { class: "empty" }, el("b", {}, "Nothing found"), "Try the original title, or describe it.")]));
}

$("#fd-form").onsubmit = (event) => {
  event.preventDefault();
  const q = new FormData(event.target).get("q").trim();
  if (q) find(q);
};
$("#fd-key").onsubmit = async (event) => {
  event.preventDefault();
  const answer = await window.drowse.setTmdbKey(new FormData(event.target).get("key"));
  $("#fd-key-error").textContent = answer.ok ? "" : answer.error;
  if (answer.ok) { event.target.reset(); $("#fd-key").hidden = true; if (lastQuery) find(lastQuery); }
};
