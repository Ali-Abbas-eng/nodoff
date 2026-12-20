// Presses Netflix's own "Skip Intro", "Continue watching" and "Next episode" buttons.
// The button list and the way of pressing them come from EndlessFlix 3.0
// (https://github.com/jeed2424/EndlessFlix), MIT licensed: see ENDLESSFLIX-LICENSE.txt.
// Runs in Netflix's own page, because only there can its player be told to play.
(() => {
  if (window.__nodoffFlow) return; // already running in this tab
  window.__nodoffFlow = true;

  const BUTTONS = {
    still_here: [
      '[data-uia="interrupt-autoplay-continue"]',
      ".interrupter-actions > .nf-icon-button:first-child",
      '[aria-label^="Continue Playing"]',
    ],
    skip_intro: [
      '[data-uia="player-skip-intro"]',
      '[aria-label="Skip Intro"]',
      ".skip-credits > a",
      ".watch-video--skip-content > button",
    ],
    // Not EndlessFlix's '[aria-label^="Next episode"]': the player's control bar has a
    // button by nearly that name, and pressing it would skip whole episodes.
    next_episode: ['[data-uia^="next-episode-seamless-button"]', ".WatchNext-autoplay"],
  };
  const RETRY = 1500; // a button that is still there after this long did not react
  const TRIES = 4;
  const FORGET = 60000; // Netflix may show the same button again in a later episode

  let on = {}; // which of BUTTONS to press; the Nodoff app decides
  const pressed = new WeakMap(); // button -> { tries, at }
  let lastLook = 0;
  let lastInput = 0;

  function play() {
    try {
      const { videoPlayer } = window.netflix.appContext.state.playerApp.getAPI();
      const ids = videoPlayer.getAllPlayerSessionIds();
      const id = ids.find((name) => String(name).startsWith("watch")) ?? ids[0];
      videoPlayer.getVideoPlayerBySessionId(id).play();
    } catch {
      // no player on this page
    }
  }

  // Netflix sometimes pauses after one of its buttons is pressed by a script.
  function keepPlaying() {
    const since = Date.now();
    for (const wait of [500, 1000, 1500, 2000]) {
      setTimeout(() => {
        if (lastInput < since && document.querySelector("video")?.paused) play();
      }, wait);
    }
  }

  function press(button, kind) {
    let before = pressed.get(button);
    if (!before || Date.now() - before.at > FORGET) before = { tries: 0, at: 0 };
    if (before.tries >= TRIES || Date.now() - before.at < RETRY) return false;
    if (!button.getClientRects().length) return false; // there, but not shown
    pressed.set(button, { tries: before.tries + 1, at: Date.now() });
    const playing = !document.querySelector("video")?.paused;
    const how = { bubbles: true, cancelable: true, composed: true, pointerType: "mouse", isPrimary: true };
    button.dispatchEvent(new PointerEvent("pointerdown", how));
    button.dispatchEvent(new PointerEvent("pointerup", how));
    button.click();
    if (playing || kind === "still_here") keepPlaying();
    return true;
  }

  function look() {
    lastLook = Date.now();
    if (!location.pathname.startsWith("/watch/")) return;
    for (const [kind, selectors] of Object.entries(BUTTONS)) {
      if (!on[kind]) continue;
      for (const button of document.querySelectorAll(selectors.join(","))) {
        if (press(button, kind)) break;
      }
    }
  }

  window.addEventListener("message", (event) => {
    if (event.source === window && event.data?.nodoff === "flow") on = event.data.on ?? {};
  });
  for (const name of ["pointerdown", "keydown"]) {
    window.addEventListener(name, (event) => event.isTrusted && (lastInput = Date.now()), true);
  }
  // The observer notices a button at once, even in a background tab where timers are slow.
  // The timer catches what it skipped, and tries again when a press did nothing.
  new MutationObserver(() => Date.now() - lastLook > 250 && look()).observe(document.documentElement, {
    childList: true,
    subtree: true,
  });
  setInterval(look, 1000);
})();
