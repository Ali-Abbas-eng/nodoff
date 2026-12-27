// The corner card: this site works in the Drowse app, so offer to switch to it, once per tab.
// Until you've chosen the app 7 times in your last 10 visits, it goes away by itself after 15 s.
// After that, switching is the default: it switches after 15 s unless you say "No, Stay Here".
(() => {
  "use strict";
  if (window.__drowseOffer || window.top !== window) return;
  window.__drowseOffer = true;

  const SECONDS = 15;
  const SITE = location.hostname === "www.youtube.com" ? "youtube" : "netflix";
  const NAME = SITE === "youtube" ? "YouTube" : "Netflix";
  const SHOWN = "drowse:offered"; // this tab already asked

  const ask = (message) => new Promise((resolve) => {
    try {
      chrome.runtime.sendMessage(message, (reply) => resolve(chrome.runtime.lastError ? null : reply));
    } catch {
      resolve(null); // the extension was reloaded
    }
  });

  // Where to carry on in the app: the same page, and on YouTube the same moment of the video.
  function target() {
    const url = new URL(location.href);
    const video = document.querySelector("video");
    if (SITE === "youtube" && url.pathname === "/watch" && video && video.currentTime > 5) {
      url.searchParams.set("t", `${Math.floor(video.currentTime)}s`);
    }
    return url.href;
  }

  function card(auto) {
    const host = document.createElement("div");
    host.style.cssText = "position:fixed;right:24px;bottom:24px;z-index:2147483647";
    const root = host.attachShadow({ mode: "closed" });
    root.innerHTML = `<style>
      .card{width:330px;box-sizing:border-box;background:#17130ef5;border:1px solid #6b4d2a;border-radius:10px;color:#ece8e1;
        font:14px/1.4 "Segoe UI",system-ui,sans-serif;box-shadow:0 8px 28px #000a;overflow:hidden;transition:opacity .3s,transform .3s}
      .card.gone{opacity:0;transform:translateY(8px)}
      .top{display:flex;gap:12px;padding:14px 16px 12px}
      svg{flex:none;width:22px;height:22px;fill:#e8a75a;margin-top:1px}
      b{display:block;font-size:15px;font-weight:600}
      p{margin:2px 0 0;color:#b9b2a7}
      .row{display:flex;gap:8px;justify-content:flex-end;padding:0 16px 14px}
      button{all:unset;box-sizing:border-box;cursor:pointer;border-radius:7px;padding:7px 14px;font-weight:600;color:#e8a75a;border:1px solid #6b4d2a}
      button:hover{background:#33291d}
      button.main{background:#e8a75a;border-color:#e8a75a;color:#1d1409}
      button.main:hover{background:#f2b96f}
      button:focus-visible{outline:2px solid #e8a75a;outline-offset:2px}
      .bar{height:3px;background:#e8a75a;transform-origin:left;opacity:.8}
    </style>
    <div class="card" role="group" aria-label="Drowse">
      <div class="top"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M20 14.5A8.5 8.5 0 0 1 9.5 4 8.5 8.5 0 1 0 20 14.5Z"/></svg>
        <div><b id="title"></b><p id="text" aria-live="polite"></p></div></div>
      <div class="row"><button id="second" type="button"></button><button id="first" class="main" type="button"></button></div>
      <div class="bar" id="bar"></div>
    </div>`;
    const $ = (id) => root.getElementById(id);
    const box = root.querySelector(".card");
    let left = SECONDS * 1000, last = performance.now(), held = false, done = false, timer = 0;

    function words() {
      const seconds = Math.ceil(left / 1000);
      if (auto) {
        $("title").textContent = `${NAME} works in the Drowse app`;
        $("text").textContent = `Switching to it in ${seconds} s`;
      } else {
        $("title").textContent = `${NAME} works in the Drowse app`;
        $("text").textContent = "Switch to the app?";
      }
      $("bar").style.transform = `scaleX(${Math.max(0, left / (SECONDS * 1000))})`;
    }
    if (auto) {
      $("first").textContent = "No, Stay Here";
      $("second").textContent = "Switch now";
      $("first").onclick = () => stay("no");
      $("second").onclick = () => go("yes");
    } else {
      $("first").textContent = "Switch to the app";
      $("second").textContent = "No";
      $("first").onclick = () => go("yes");
      $("second").onclick = () => stay("no");
    }

    function close() {
      done = true;
      clearInterval(timer);
      box.classList.add("gone");
      setTimeout(() => host.remove(), 350);
    }
    function stay(answer) {
      if (done) return;
      close();
      ask({ native: "answer", site: SITE, answer });
    }
    async function go(answer) {
      if (done) return;
      done = true;
      clearInterval(timer);
      for (const video of document.querySelectorAll("video")) video.pause(); // so the site keeps the place
      const url = target();
      $("text").textContent = "Opening Drowse…";
      for (const button of root.querySelectorAll("button")) button.disabled = true;
      $("bar").style.transform = "scaleX(0)";
      const reply = await ask({ native: "open", site: SITE, url, answer });
      if (reply?.ok) return; // the tab closes
      $("text").textContent = `Couldn’t open Drowse${reply?.error ? `: ${reply.error}` : ""}`;
      setTimeout(close, 6000);
    }

    // Reading it, or about to click: the countdown waits.
    root.addEventListener("pointerover", () => (held = true));
    root.addEventListener("pointerout", () => (held = false));
    root.addEventListener("focusin", () => (held = true));
    root.addEventListener("focusout", () => (held = false));
    timer = setInterval(() => {
      const now = performance.now();
      if (!held && !document.hidden) left -= now - last;
      last = now;
      if (left <= 0) {
        if (auto) go("auto");
        else stay("ignored");
        return;
      }
      words();
    }, 200);
    words();

    const place = () => {
      const parent = document.fullscreenElement ?? document.body;
      if (host.parentNode !== parent) parent.append(host);
    };
    document.addEventListener("fullscreenchange", place);
    place();
  }

  (async () => {
    try {
      if (sessionStorage.getItem(SHOWN)) return;
    } catch {
      return; // storage blocked: better not to ask on every page
    }
    const plan = await ask({ native: "offer", site: SITE });
    if (!plan?.show) return; // Drowse isn't installed on this PC
    try { sessionStorage.setItem(SHOWN, "1"); } catch { /* still ask once */ }
    card(Boolean(plan.auto));
  })();
})();
