// Passes messages between Netflix or YouTube tabs and the Drowse app on this computer,
// and opens the app when you choose to switch to it.
const APP = "http://127.0.0.1:47615";
const SITES = ["https://www.netflix.com/*", "https://www.youtube.com/*"];
const VERSION = chrome.runtime.getManifest().version;

// Updating Drowse updates these files; reloading picks them up without the user.
// Once per version: if the files are not the new ones, Chrome would disable us for looping.
async function update(version) {
  const { reloadedFor } = await chrome.storage.local.get("reloadedFor");
  if (reloadedFor === version) return;
  await chrome.storage.local.set({ reloadedFor: version });
  chrome.runtime.reload();
}

// --- "switch to the app?" ---
// The corner card asks on each visit. Choosing the app 7 times in the last 10 visits to a site makes
// switching the default there; switches that happened by default don't count as choosing it.
const HOST = "com.drowse.app"; // the small program that opens the Drowse app
const KEEP = 10, NEEDED = 7;

const visitsKey = (site) => `switch:${site === "youtube" ? "youtube" : "netflix"}`;
async function visits(site) {
  return (await chrome.storage.local.get(visitsKey(site)))[visitsKey(site)] ?? [];
}
async function note(site, answer) {
  await chrome.storage.local.set({ [visitsKey(site)]: [...(await visits(site)), answer].slice(-KEEP) });
}

function toHost(message) {
  return new Promise((resolve) => {
    try {
      chrome.runtime.sendNativeMessage(HOST, message, (reply) =>
        resolve(chrome.runtime.lastError ? { ok: false, error: chrome.runtime.lastError.message } : reply ?? { ok: false }));
    } catch (error) {
      resolve({ ok: false, error: String(error) });
    }
  });
}

// Whether Drowse is installed here: asked once in a while, not on every page.
async function hostReady() {
  const { host } = await chrome.storage.session.get("host");
  if (host && Date.now() - host < 6 * 3600 * 1000) return true;
  const reply = await toHost({ ping: true });
  if (reply.ok) await chrome.storage.session.set({ host: Date.now() });
  return Boolean(reply.ok);
}

async function offer(message, sender) {
  if (message.native === "offer") {
    if (!(await hostReady())) return { show: false };
    const yes = (await visits(message.site)).filter((answer) => answer === "yes").length;
    return { show: true, auto: yes >= NEEDED };
  }
  if (message.native === "answer") {
    if (message.answer === "no" || message.answer === "ignored") await note(message.site, message.answer);
    return { ok: true };
  }
  if (message.native === "open") {
    if (message.answer === "yes") await note(message.site, "yes");
    const reply = await toHost({ open: String(message.url) });
    if (reply.ok && sender.tab?.id != null) setTimeout(() => chrome.tabs.remove(sender.tab.id).catch(() => {}), 400);
    if (!reply.ok) await chrome.storage.session.remove("host");
    return reply;
  }
  return null;
}

chrome.runtime.onMessage.addListener((message, sender, reply) => {
  if (message.native) {
    offer(message, sender).then(reply, () => reply(null));
    return true;
  }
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
    chrome.scripting.executeScript({ target, files: ["offer.js"] }).catch(() => {});
  }
});
