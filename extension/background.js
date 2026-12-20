// Passes messages between Netflix or YouTube tabs and the Nodoff app on this computer.
const APP = "http://127.0.0.1:47615";
const SITES = ["https://www.netflix.com/*", "https://www.youtube.com/*"];
const VERSION = chrome.runtime.getManifest().version;

// Updating Nodoff updates these files; reloading picks them up without the user.
// Once per version: if the files are not the new ones, Chrome would disable us for looping.
async function update(version) {
  const { reloadedFor } = await chrome.storage.local.get("reloadedFor");
  if (reloadedFor === version) return;
  await chrome.storage.local.set({ reloadedFor: version });
  chrome.runtime.reload();
}

chrome.runtime.onMessage.addListener((message, _sender, reply) => {
  fetch(`${APP}/${message.to}`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(message.body),
    signal: AbortSignal.timeout(3000),
  })
    .then((response) => (response.ok ? response.json() : null))
    .then((answer) => {
      if (answer?.version && answer.version !== VERSION) update(answer.version);
      reply(answer);
    })
    .catch(() => reply(null)); // the app is not running
  return true; // the reply comes later
});

// Tabs that were already open never got the scripts: add them, so nothing needs a reload.
chrome.runtime.onInstalled.addListener(async () => {
  for (const tab of await chrome.tabs.query({ url: SITES })) {
    const target = { tabId: tab.id };
    chrome.scripting.executeScript({ target, files: ["page.js"], world: "MAIN" }).catch(() => {});
    if (tab.url?.startsWith("https://www.netflix.com/")) {
      chrome.scripting.executeScript({ target, files: ["flow.js"], world: "MAIN" }).catch(() => {});
    }
    chrome.scripting.executeScript({ target, files: ["content.js"] }).catch(() => {});
  }
});
