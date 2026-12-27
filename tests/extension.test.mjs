// The extension's "switch to the app?" rules, run against a stand-in for the browser.
// node --test tests/extension.test.mjs
import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import test from "node:test";
import vm from "node:vm";

const plain = (value) => (value === undefined ? undefined : JSON.parse(JSON.stringify(value))); // objects from the stand-in's own realm
const here = path.dirname(new URL(import.meta.url).pathname.replace(/^\/(\w:)/, "$1"));
const code = fs.readFileSync(path.join(here, "..", "extension", "background.js"), "utf8");

function browser({ host = true } = {}) {
  const store = () => {
    const data = {};
    return {
      data,
      get: async (key) => (key in data ? { [key]: structuredClone(data[key]) } : {}),
      set: async (items) => Object.assign(data, structuredClone(items)),
      remove: async (key) => { delete data[key]; },
    };
  };
  const world = { listener: null, removed: [], toHost: [] };
  const runtime = {
    lastError: null,
    getManifest: () => ({ version: "1.4.0" }),
    onMessage: { addListener: (f) => (world.listener = f) },
    onInstalled: { addListener: () => {} },
    reload: () => {},
    sendNativeMessage(name, message, reply) {
      world.toHost.push(plain({ name, message }));
      setTimeout(() => {
        if (!host) {
          runtime.lastError = { message: "Specified native messaging host not found." };
          reply(undefined);
          runtime.lastError = null;
        } else {
          reply(message.open?.startsWith("https://www.") || message.ping ? { ok: true } : { ok: false, error: "no" });
        }
      }, 1);
    },
  };
  const chrome = {
    runtime,
    storage: { local: store(), session: store() },
    tabs: { remove: async (id) => world.removed.push(id), query: async () => [] },
    scripting: { executeScript: async () => {} },
  };
  vm.runInNewContext(code, { chrome, fetch: async () => ({ ok: false }), AbortSignal, setTimeout, console, structuredClone });
  world.chrome = chrome;
  world.ask = (message, tab = 7) => new Promise((resolve) => {
    assert.equal(world.listener(message, { tab: { id: tab } }, (reply) => resolve(plain(reply))), true);
  });
  return world;
}

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

test("asks with staying as the default until 7 of the last 10 visits chose the app", async () => {
  const b = browser();
  assert.deepEqual(await b.ask({ native: "offer", site: "netflix" }), { show: true, auto: false });
  for (let i = 0; i < 6; i++) await b.ask({ native: "open", site: "netflix", url: "https://www.netflix.com/browse", answer: "yes" });
  await b.ask({ native: "answer", site: "netflix", answer: "ignored" });
  assert.equal((await b.ask({ native: "offer", site: "netflix" })).auto, false);
  await b.ask({ native: "open", site: "netflix", url: "https://www.netflix.com/browse", answer: "yes" });
  assert.equal((await b.ask({ native: "offer", site: "netflix" })).auto, true);
  assert.equal((await b.ask({ native: "offer", site: "youtube" })).auto, false, "each site on its own");
});

test("switches by default don't count, and saying no often enough brings the question back", async () => {
  const b = browser();
  for (let i = 0; i < 7; i++) await b.ask({ native: "open", site: "youtube", url: "https://www.youtube.com/", answer: "yes" });
  for (let i = 0; i < 20; i++) await b.ask({ native: "open", site: "youtube", url: "https://www.youtube.com/", answer: "auto" });
  assert.equal((await b.ask({ native: "offer", site: "youtube" })).auto, true);
  assert.deepEqual(plain(b.chrome.storage.local.data["switch:youtube"]), Array(7).fill("yes"));
  await b.ask({ native: "answer", site: "youtube", answer: "no" });
  await b.ask({ native: "answer", site: "youtube", answer: "no" });
  await b.ask({ native: "answer", site: "youtube", answer: "no" });
  assert.equal((await b.ask({ native: "offer", site: "youtube" })).auto, true, "7 of the last 10 are still yes");
  await b.ask({ native: "answer", site: "youtube", answer: "no" });
  assert.equal((await b.ask({ native: "offer", site: "youtube" })).auto, false);
  assert.equal(b.chrome.storage.local.data["switch:youtube"].length, 10);
});

test("opening closes the tab once Drowse is on its way", async () => {
  const b = browser();
  assert.deepEqual(await b.ask({ native: "open", site: "netflix", url: "https://www.netflix.com/watch/1", answer: "yes" }, 42), { ok: true });
  assert.deepEqual(b.toHost.at(-1), { name: "com.drowse.app", message: { open: "https://www.netflix.com/watch/1" } });
  await sleep(500);
  assert.deepEqual(b.removed, [42]);
});

test("without Drowse on this PC it never asks", async () => {
  const b = browser({ host: false });
  assert.deepEqual(await b.ask({ native: "offer", site: "netflix" }), { show: false });
  const reply = await b.ask({ native: "open", site: "netflix", url: "https://www.netflix.com/", answer: "yes" });
  assert.equal(reply.ok, false);
  await sleep(500);
  assert.deepEqual(b.removed, [], "the tab stays when the app can't open");
});

test("the host is asked whether it's there once, not on every page", async () => {
  const b = browser();
  await b.ask({ native: "offer", site: "netflix" });
  await b.ask({ native: "offer", site: "netflix" });
  await b.ask({ native: "offer", site: "youtube" });
  assert.equal(b.toHost.filter((m) => m.message.ping).length, 1);
});
