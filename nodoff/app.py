"""Ties the parts together. The engine is only ever touched on the main thread."""

import logging
import math
import queue
import threading
import time
import tkinter as tk
import uuid
import webbrowser
from dataclasses import asdict
from datetime import datetime

import pystray
from PIL import Image, ImageDraw

from . import engine as e
from . import startup, windows
from .audio import Listener
from .config import HOME, PORT, Store
from .overlay import Overlay
from .server import serve
from .speech import Ears

log = logging.getLogger(__name__)

TRIAL_SECONDS = 30
UNDO_TEXT = {
    "said_no": "Good night. Shutting down",
    "asked": "Shutting down",
    "after_episode": "Episode over. Shutting down",
}


def icon_image(color: str = "#e8a75a", size: int = 64) -> Image.Image:
    """A crescent moon."""
    big = size * 4
    image = Image.new("RGBA", (big, big))
    draw = ImageDraw.Draw(image)
    draw.ellipse((big * 0.08, big * 0.08, big * 0.92, big * 0.92), fill=color)
    draw.ellipse((big * 0.34, big * -0.02, big * 1.06, big * 0.70), fill=(0, 0, 0, 0))
    return image.resize((size, size), Image.Resampling.LANCZOS)


class App:
    def __init__(self, store: Store | None = None, port: int = PORT):
        self.store = store or Store()
        self.engine = e.Engine(self.store.settings)
        self.events: queue.Queue = queue.Queue()
        self.port = port
        self.page = ""  # which Netflix tab load is reporting
        self.connected_at = float("-inf")
        self.was_on_duty = False
        self.trial_state = ""  # "", "loading" or "asking"
        self.trial_since = 0.0
        self.notice = ("", 0.0)
        self.last_refresh = 0.0
        self.duck: float | None = None
        self.off = False
        self.saved_shutdown = False

        self.root = tk.Tk()
        self.root.withdraw()
        self.overlay = Overlay(self.root)
        self.input = windows.InputWatcher()
        self.ears = Ears(lambda intent: self.post(self.engine_heard, intent))
        self.listener = Listener(self.ears.hear, lambda: self.store.settings.microphone)
        self.server = serve(self, port)
        self.tray = pystray.Icon("Nodoff", icon_image(), "Nodoff", menu=pystray.Menu(
            pystray.MenuItem("Settings and history", lambda: self.open_page(), default=True),
            pystray.MenuItem("Show me a practice check", lambda: self.post(self.start_trial)),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("Start with Windows", lambda: self.toggle_startup(), checked=lambda _: startup.enabled()),
            pystray.MenuItem("Quit until next time", lambda: self.post(self.quit)),
            pystray.MenuItem("Turn off completely", lambda: self.post(self.turn_off)),
        ))  # fmt: skip

    # --- plumbing ---

    def post(self, call, *args) -> None:
        self.events.put((call, args))

    def run(self) -> None:
        self.tray.run_detached()
        self.root.after(100, self.loop)
        self.root.mainloop()

    def quit(self) -> None:
        self.off = True
        windows.stay_on(False)
        self.listener.stop()
        self.ears.unload()
        self.tray.stop()
        self.server.shutdown()
        self.root.destroy()

    def toggle_startup(self) -> None:
        startup.disable() if startup.enabled() else startup.enable()

    def turn_off(self) -> None:
        """Stop now and stay off, until the user opens Nodoff again."""
        try:
            startup.disable()
        finally:
            self.quit()

    def open_page(self) -> None:
        webbrowser.open(f"http://127.0.0.1:{self.port}/")

    def loop(self) -> None:
        try:
            while not self.events.empty():
                call, args = self.events.get()
                call(*args)
            if not self.off:
                self.step()
        except Exception:
            log.exception("main loop")  # one bad moment must not stop the shutdown later
        if not self.off:
            self.root.after(100, self.loop)

    # --- once every 100 ms ---

    def step(self) -> None:
        now, wall = time.monotonic(), datetime.now()
        if self.input.used():
            self.engine.user_input(now, wall)
        hearing = self.listener.ok and self.ears.ready

        if self.trial_state == "loading" and (hearing or now - self.trial_since > 60):
            self.trial_state = "asking"
            self.engine.trial(now, wall, TRIAL_SECONDS)

        # Only a dead microphone counts as one. If just the speech model is missing, still ask:
        # a key or the mouse can answer.
        effect = self.engine.tick(now, wall, self.listener.ok)
        if self.trial_state == "asking" and (effect or not self.engine.asking):
            self.trial_state = ""
            self.engine.reset_session()
            self.say("Practice: the PC would shut down now" if effect else "Practice: you are awake, so nothing happens")
        elif effect:
            self.fell_asleep(effect.reason)
        elif not self.engine.asking and self.engine.state != e.BLIND:
            self.saved_shutdown = False

        self.prepare(now)
        self.duck = self.store.settings.duck_volume if self.engine.asking else None
        self.draw(now, hearing)

    def prepare(self, now: float) -> None:
        """Have the microphone and the model ready while on duty, and only then."""
        busy = self.engine.on_duty or self.trial_state == "loading"
        if busy != self.was_on_duty:
            self.was_on_duty = busy
            windows.stay_on(busy)
            if busy:
                self.listener.start()
                self.ears.load()
                self.last_refresh = now
            else:
                self.listener.stop()
                self.ears.unload()
            self.tray.title = "Nodoff: on duty" if busy else "Nodoff"
        # Just before asking, see whether the headset was put on or taken off.
        due = self.engine.next_check - now
        if self.engine.state == e.WATCHING and 0 < due < 15 and now - self.last_refresh > 30:
            self.last_refresh = now
            self.listener.refresh()

    def draw(self, now: float, hearing: bool) -> None:
        left = max(0, math.ceil(self.engine.bar_end - now))
        if self.engine.state == e.CHECKING:
            hint = "Say yes, or press any key" if hearing else "Press any key or move the mouse"
            self.overlay.show("Still watching?", hint, self.engine.progress(now))
        elif self.engine.state == e.UNDO:
            text = UNDO_TEXT.get(self.engine.undo_reason, "Shutting down")
            self.overlay.show(f"{text} in {left}", "Say stop, or press any key", self.engine.progress(now))
        elif self.trial_state == "loading":
            self.overlay.show("Getting ready to listen", "The first time can take a minute", None)
        elif now < self.notice[1]:
            self.overlay.show(self.notice[0], "", None)
        else:
            self.overlay.hide()

    def say(self, text: str, seconds: float = 4) -> None:
        self.notice = (text, time.monotonic() + seconds)

    # --- what happens ---

    def engine_heard(self, intent) -> None:
        self.engine.heard(intent, time.monotonic(), datetime.now())

    def start_trial(self) -> None:
        if not self.trial_state and not self.engine.asking:
            self.trial_state, self.trial_since = "loading", time.monotonic()

    def fell_asleep(self, reason: str) -> None:
        log.info("shutting down: %s", reason)
        practice = self.store.settings.practice
        if not self.saved_shutdown:
            self.save_night(reason, practice)
        if practice:
            self.say("Practice mode: the PC would have shut down now", 8)
            self.engine.reset_session()
            return
        # If Windows refuses, the engine stays where it is and this runs again.
        self.saved_shutdown = True
        self.engine.bar_end = time.monotonic() + 15
        threading.Thread(target=windows.shut_down, daemon=True).start()

    def save_night(self, reason: str, practice: bool) -> None:
        engine, mark, now = self.engine, self.engine.mark, datetime.now()
        stamp = lambda when: when.isoformat(timespec="seconds") if when else None  # noqa: E731
        try:  # a full disk must not keep the PC on
            if mark:
                bookmark = {**mark, "id": uuid.uuid4().hex, "page": self.page, "saved": stamp(now)}
                self.store.set_bookmark(mark["show_id"], bookmark)
            playing = engine.playback
            self.store.add_night({
                "shutdown": stamp(now), "reason": reason, "practice": practice,
                "awake": stamp(engine.awake_at), "asked": stamp(engine.asked_at if mark else None),
                "answered": engine.checks_answered,
                "show": mark["show"] if mark else playing.show if playing else "",
                "episode": mark["episode"] if mark else playing.episode if playing else "",
                "position": mark["position"] if mark else None,
            })  # fmt: skip
        except Exception:
            log.exception("could not save the night")

    # --- requests from the extension and the settings page (other threads) ---

    def on_report(self, body: dict) -> dict:
        state, page = body.get("state"), str(body.get("page", ""))[:64]
        playback = None
        if state is not None:
            playback = e.Playback(
                playing=state["playing"] is True,
                movie_id=str(state["movieId"])[:32], show_id=str(state["showId"])[:32],
                show=str(state["show"])[:200], episode=str(state["episode"])[:200],
                position=max(0.0, float(state["position"])), duration=max(0.0, float(state["duration"])),
            )  # fmt: skip
        self.post(self.reported, playback, page)
        return {"duck": self.duck, "resume": self.bookmark_for(playback, page)}

    def reported(self, playback, page: str) -> None:
        now = self.connected_at = time.monotonic()
        # With two Netflix tabs open, one that is playing beats one that is not.
        if page != self.page and self.engine.playback and self.engine.playback.playing:
            if now - self.engine.last_report < e.LOST_AFTER and not (playback and playback.playing):
                return
        self.page = page
        self.engine.report(playback, now)

    def bookmark_for(self, playback, page: str) -> dict | None:
        if playback is None:
            return None
        with self.store.lock:
            for mark in self.store.bookmarks.values():
                same = mark["show_id"] == playback.show_id or mark["movie_id"] == playback.movie_id
                if same and mark["page"] != page:  # never in the tab where it was just made
                    return {
                        "id": mark["id"], "movieId": mark["movie_id"],
                        "position": mark["position"], "episode": mark["episode"],
                    }  # fmt: skip
        return None

    def on_resumed(self, body: dict) -> dict:
        with self.store.lock:
            for show_id, mark in list(self.store.bookmarks.items()):
                if mark["id"] == body["id"]:
                    self.store.clear_bookmark(show_id)
        return {}

    def on_settings(self, body: dict) -> dict:
        self.store.save_settings(body)
        return asdict(self.store.settings)

    def on_clear(self, _body: dict) -> dict:
        self.store.clear_history()
        return {}

    def on_trial(self, _body: dict) -> dict:
        self.post(self.start_trial)
        return {}

    def state(self) -> dict:
        with self.store.lock:
            return {
                "settings": asdict(self.store.settings),
                "history": self.store.history[-60:],
                "connected": time.monotonic() - self.connected_at < 5,
                "state": self.engine.state,
                "microphone": self.listener.microphone,
                "problem": self.ears.failed,
                "folder": str(HOME),
            }
