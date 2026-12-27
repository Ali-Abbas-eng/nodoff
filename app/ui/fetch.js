const $ = (s) => document.querySelector(s);
for (const what of ["back", "forward", "reload", "cancel"]) $(`#${what}`).onclick = () => fetchUi.nav(what);
$("#go").onsubmit = (event) => { event.preventDefault(); fetchUi.nav("go", $("#address").value.trim()); };
fetchUi.onUrl(({ url, back, forward }) => {
  if (document.activeElement !== $("#address")) $("#address").value = url.startsWith("data:") ? "" : url;
  $("#back").disabled = !back;
  $("#forward").disabled = !forward;
});
fetchUi.onState(({ message, vpn }) => {
  $("#note").textContent = message ?? "";
  $("#note").title = message ?? "";
  const badge = $("#vpn");
  badge.className = `vpn ${vpn === "off" ? "off" : vpn && vpn !== "connecting" ? "on" : ""}`;
  badge.lastElementChild.textContent = vpn === "off" ? "VPN off: nothing loads" : vpn === "connecting" || !vpn ? "Connecting…" : vpn;
});
