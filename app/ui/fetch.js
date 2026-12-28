const $ = (s) => document.querySelector(s);
for (const what of ["back", "forward", "reload", "cancel"]) $(`#${what}`).onclick = () => fetchUi.nav(what);
$("#go").onsubmit = (event) => { event.preventDefault(); fetchUi.nav("go", $("#address").value.trim()); };
fetchUi.onUrl(({ url, back, forward }) => {
  if (document.activeElement !== $("#address")) $("#address").value = url.startsWith("data:") ? "" : url;
  $("#back").disabled = !back;
  $("#forward").disabled = !forward;
});
fetchUi.onState(({ message, vpn, phase, streams, tv, guess }) => {
  // Once a video has played on the page, its stream can go to Drowse.
  $("#watch").hidden = !(phase === "browsing" && streams > 0);
  $("#which").hidden = !tv;
  if (guess && !$("#season").value && !$("#episode").value) { $("#season").value = guess.season; $("#episode").value = guess.episode; }
  $("#note").textContent = message ?? "";
  $("#note").title = message ?? "";
  const badge = $("#vpn");
  badge.className = `vpn ${vpn === "off" ? "off" : vpn && vpn !== "connecting" ? "on" : ""}`;
  badge.lastElementChild.textContent = vpn === "off" ? "VPN off: nothing loads" : vpn === "connecting" || !vpn ? "Connecting…" : vpn;
});
$("#watch-go").onclick = async () => {
  const button = $("#watch-go");
  button.disabled = true;
  button.textContent = "Checking…";
  const answer = await fetchUi.nav("watch", JSON.stringify({ season: $("#season").value, episode: $("#episode").value }));
  button.disabled = false;
  button.textContent = "Watch in Drowse";
  if (answer && !answer.ok) $("#note").textContent = answer.error;
};
