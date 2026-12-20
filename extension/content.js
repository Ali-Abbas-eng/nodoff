// Reports what is playing once a second and does what the app answers.
if (!window.__nodoffContent) {
window.__nodoffContent = true;
const page = crypto.randomUUID();
let ducked = null; // { video, from, factor, to }
let resuming = null; // { id, tries }
let offer = null; // the "go back" button
let waiting = false;

function send(to, body) {
  return new Promise((resolve) => {
    try {
      chrome.runtime.sendMessage({ to, body }, (reply) => resolve(chrome.runtime.lastError ? null : reply));
    } catch {
      resolve(null); // the extension was reloaded; this tab needs a refresh
    }
  });
}

function setVolume(factor) {
  const video = document.querySelector("video");
  if (ducked && (!factor || ducked.video !== video)) {
    // Leave it alone if the user changed the volume meanwhile.
    if (Math.abs(ducked.video.volume - ducked.to) < 0.01) ducked.video.volume = ducked.from;
    ducked = null;
  }
  if (!factor || !video) return;
  if (ducked && Math.abs(video.volume - ducked.to) >= 0.01) ducked.from = video.volume; // the user changed it
  if (!ducked) ducked = { video, from: video.volume };
  if (ducked.factor !== factor || Math.abs(video.volume - ducked.to) >= 0.01) {
    ducked.factor = factor;
    ducked.to = ducked.from * factor;
    video.volume = ducked.to;
  }
}

function removeOffer() {
  offer?.host.remove();
  offer = null;
}

function clock(seconds) {
  const s = Math.floor(seconds);
  const parts = [Math.floor(s / 3600), Math.floor(s / 60) % 60, s % 60];
  if (!parts[0]) parts.shift();
  return parts.map((n, i) => (i ? String(n).padStart(2, "0") : n)).join(":");
}

function showOffer(resume) {
  const parent = document.fullscreenElement ?? document.body;
  if (offer?.id === resume.id) {
    if (offer.host.parentNode !== parent) parent.append(offer.host);
    if (Date.now() > offer.until) offer.host.style.display = "none";
    return;
  }
  removeOffer();
  const host = document.createElement("div");
  host.style.cssText = "position:fixed;right:32px;top:32px;z-index:2147483647";
  const root = host.attachShadow({ mode: "closed" });
  root.innerHTML = `<style>
    div{display:flex;background:#17130ef2;border:1px solid #6b4d2a;border-radius:8px;overflow:hidden;
      font:15px/1.4 "Segoe UI",system-ui,sans-serif}
    button{all:unset;box-sizing:border-box;cursor:pointer;color:#e8a75a;padding:11px 16px}
    button:hover{background:#33291d}
    button:focus-visible{outline:2px solid #e8a75a;outline-offset:-2px}
    #no{border-left:1px solid #6b4d2a;padding:11px 14px}
  </style><div><button id="go"></button><button id="no" aria-label="Dismiss">✕</button></div>`;
  const episode = resume.movieId.startsWith("yt:") ? "" : resume.episode.split(" ")[0];
  const where = [episode, clock(resume.position)].filter(Boolean).join(", ");
  root.getElementById("go").textContent = `Go back to where you fell asleep (${where})`;
  root.getElementById("go").onclick = (event) => {
    event.stopPropagation();
    const youtube = resume.movieId.startsWith("yt:");
    // The right episode or video then resumes by itself.
    location.assign(youtube ? `/watch?v=${resume.movieId.slice(3)}` : `/watch/${resume.movieId}`);
  };
  root.getElementById("no").onclick = (event) => {
    event.stopPropagation();
    removeOffer();
    send("resumed", { id: resume.id });
  };
  parent.append(host);
  offer = { id: resume.id, host, until: Date.now() + 60000 };
}

function resume(state, target) {
  if (state.movieId !== target.movieId) {
    if (state.named) showOffer(target);
    return;
  }
  removeOffer();
  if (!state.duration || state.position <= 0) return; // the player is not ready yet
  if (resuming?.id !== target.id) resuming = { id: target.id, tries: 0 };
  const arrived = resuming.tries > 0 && Math.abs(state.position - target.position) < 15;
  if (arrived || resuming.tries >= 8) {
    if (arrived) send("resumed", { id: target.id });
    return;
  }
  resuming.tries += 1;
  window.postMessage({ nodoff: "seek", seconds: target.position }, location.origin);
}

window.addEventListener("message", async (event) => {
  if (event.source !== window || event.data?.nodoff !== "state" || waiting) return;
  const { state } = event.data;
  waiting = true;
  const reply = await send("report", { page, state });
  waiting = false;
  setVolume(reply?.duck);
  // After an update the new copy of this script speaks for the tab, not this one.
  if (chrome.runtime?.id) window.postMessage({ nodoff: "flow", on: reply?.flow ?? {} }, location.origin);
  if (state && reply?.resume) resume(state, reply.resume);
  else removeOffer();
});
}
