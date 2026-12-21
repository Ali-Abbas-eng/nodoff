"""Ties the parts together. The engine is only ever touched on the main thread."""

import csv
import io
import json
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

from . import browsers, learn, startup, windows
from . import engine as e
from .audio import Listener, microphones
from .config import FLOW, HOME, PORT, Store
from .overlay import Overlay
from .server import serve
from .speech import Ears

log = logging.getLogger(__name__)

WINDOW_TITLE = r"Nodoff( · \w+)?"
TRIAL_SECONDS = 30
MIC_TEST_SECONDS = 90
FADE_AFTER, FADE_OVER, FADE_TO = 10 * 60, 20 * 60, 0.35  # seconds without a sign of life, and how far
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
        if not self.store.knows_switch:  # from before there was a switch: "off" was not starting with Windows
            self.store.save_settings({"enabled": startup.enabled()})
        self.engine = e.Engine(self.store.settings, self.first_minutes)
        self.extension_version = json.loads(browsers.EXTENSION_FOLDER.joinpath("manifest.json").read_text())["version"]
        self.mic_test_until = 0.0
        self.heard: dict | None = None  # the last thing heard during a microphone test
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
        self.opened = 0  # counts requests to see the window, so an open one goes to its first page

        self.root = tk.Tk()
        self.root.withdraw()
        self.overlay = Overlay(self.root)
        self.input = windows.InputWatcher()
        self.ears = Ears(lambda intent, said: self.post(self.engine_heard, intent, said))
        self.listener = Listener(self.ears.hear, lambda: self.store.settings.microphone)
        self.server = serve(self, port)
        self.tray = pystray.Icon("Nodoff", icon_image(), "Nodoff", menu=pystray.Menu(
            pystray.MenuItem("Open Nodoff", lambda: self.open_window(), default=True),
            pystray.MenuItem("Nodoff is on", lambda: self.switch_from_tray(), checked=lambda _: self.store.settings.enabled),
            pystray.MenuItem("Show me a practice check", lambda: self.post(self.start_trial)),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("Quit", lambda: self.post(self.quit)),
        ))  # fmt: skip
        self.show_switch()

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

    def switch(self, on: bool) -> None:
        """The one on/off switch. Off lasts through restarts; on includes starting with Windows."""
        self.store.save_settings({"enabled": on})
        self.post(self.switched)
        startup.enable() if on else startup.disable()

    def switched(self) -> None:
        self.engine.resume_tonight()
        if not self.store.settings.enabled:
            self.trial_state = ""
            self.engine.reset_session()
        self.show_switch()

    def show_switch(self) -> None:
        on = self.store.settings.enabled
        self.tray.icon = icon_image() if on else icon_image("#7d818a")
        self.tray.title = "Nodoff is on" if on else "Nodoff is off"
        self.tray.update_menu()

    def switch_from_tray(self) -> None:
        settings = self.store.settings
        self.switch(not settings.enabled)
        self.say(f"Nodoff is on, from {settings.night_start} to {settings.night_end}" if settings.enabled else "Nodoff is off")

    def open_window(self, page: str = "") -> None:
        self.opened += 1
        if windows.raise_window(WINDOW_TITLE):
            return  # already open: it notices and goes to its first page
        url = f"http://127.0.0.1:{self.port}/{page}"
        if not browsers.app_window(url):
            webbrowser.open(url)

    @property
    def skipping(self) -> bool:
        return bool(self.engine.quiet_until and datetime.now() < self.engine.quiet_until)

    def first_minutes(self) -> int:
        """The learned time if there is one and the user wants it, otherwise their own."""
        settings = self.store.settings
        if settings.smart_first:
            with self.store.lock:
                learned = learn.estimate(self.store.history)
            if learned and learned["minutes"]:
                return learned["minutes"]
        return settings.first_check_min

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
        self.duck = self.volume(wall)
        self.draw(now, hearing)
        if self.engine.state == e.WATCHING and not self.engine.after_episode:
            left = max(0, round((self.engine.next_check - now) / 60))
            self.tray.title = f"Nodoff: next check in {left} min" if left else "Nodoff: checking soon"

    def volume(self, wall: datetime) -> float | None:
        """How much to turn the show down: during a check, and as you drift off if wanted."""
        if self.engine.asking:
            return self.store.settings.duck_volume
        if self.store.settings.fade and self.engine.state == e.WATCHING and self.engine.awake_at:
            quiet = (wall - self.engine.awake_at).total_seconds()
            share = min(1.0, max(0.0, (quiet - FADE_AFTER) / FADE_OVER))
            if share > 0:
                return round(1 - (1 - FADE_TO) * share, 2)
        return None

    def prepare(self, now: float) -> None:
        """Have the microphone and the model ready while on duty, and only then."""
        testing = now < self.mic_test_until
        busy = self.engine.on_duty or self.trial_state == "loading" or testing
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
            self.show_switch()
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

    def engine_heard(self, intent, said: str) -> None:
        now = time.monotonic()
        if now < self.mic_test_until:
            # Words are kept only for the test screen, in memory, and only until the next ones.
            self.heard = {"kind": intent.kind if intent else "", "said": said, "at": time.time()}
            return  # a test is not an answer
        if intent:
            self.engine.heard(intent, now, datetime.now())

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
                "started": stamp(engine.started_at), "awake": stamp(engine.awake_at), "asked": stamp(engine.asked_at if mark else None),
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
        if state is not None and str(state.get("movieId", "")).startswith("yt:") and not self.store.settings.youtube:
            state = None  # YouTube is turned off in the settings
        if state is not None:
            playback = e.Playback(
                playing=state["playing"] is True,
                movie_id=str(state["movieId"])[:32], show_id=str(state["showId"])[:32],
                show=str(state["show"])[:200], episode=str(state["episode"])[:200],
                position=max(0.0, float(state["position"])), duration=max(0.0, float(state["duration"])),
            )  # fmt: skip
        self.post(self.reported, playback, page)
        return {
            "duck": self.duck, "resume": self.bookmark_for(playback, page), "version": self.extension_version,
            "flow": {name: self.store.settings.enabled and getattr(self.store.settings, name) for name in FLOW},
        }  # fmt: skip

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

    def routes(self) -> tuple[dict, dict, dict]:
        """What the extension may call, what the Nodoff window may call, and what it may read."""
        extension = {"/report": self.on_report, "/resumed": self.on_resumed}
        page = {
            "/api/settings": self.on_settings, "/api/clear": self.on_clear, "/api/trial": self.on_trial,
            "/api/tonight": self.on_tonight, "/api/switch": self.on_switch, "/api/open": self.on_open,
            "/api/browser": self.on_browser, "/api/mic": self.on_mic, "/api/welcomed": self.on_welcomed,
        }  # fmt: skip
        reads = {
            "/api/state": self.state, "/api/browsers": browsers.find, "/api/mics": microphones,
            "/api/live": self.live, "/api/nights.csv": self.nights_csv,
        }  # fmt: skip
        return extension, page, reads

    def on_settings(self, body: dict) -> dict:
        self.store.save_settings(body)
        return asdict(self.store.settings)

    def on_clear(self, _body: dict) -> dict:
        self.store.clear_history()
        return {}

    def on_trial(self, _body: dict) -> dict:
        self.post(self.start_trial)
        return {}

    def on_tonight(self, _body: dict) -> dict:
        """Take back "stop asking tonight"."""
        self.post(self.engine.resume_tonight)
        return {}

    def on_switch(self, body: dict) -> dict:
        if not isinstance(body["on"], bool):
            raise ValueError("on must be true or false")
        self.switch(body["on"])
        return {"on": self.store.settings.enabled}

    def on_open(self, _body: dict) -> dict:
        self.open_window()
        return {}

    def on_browser(self, body: dict) -> dict:
        browsers.open_extensions_page(str(body["id"]))
        folder = str(browsers.EXTENSION_FOLDER.resolve())
        self.post(self.copy, folder)
        return {"folder": folder}

    def copy(self, text: str) -> None:
        self.root.clipboard_clear()
        self.root.clipboard_append(text)

    def on_mic(self, body: dict) -> dict:
        self.mic_test_until = time.monotonic() + MIC_TEST_SECONDS if body["on"] else 0.0
        self.heard = None
        if body["on"]:
            self.listener.refresh()
        return {}

    def on_welcomed(self, _body: dict) -> dict:
        (HOME / "welcomed").touch()
        return {}

    def live(self) -> dict:
        """The fast-changing things, for the window to poll."""
        now = time.monotonic()
        testing = now < self.mic_test_until
        next_check = self.engine.next_check - now if self.engine.state == e.WATCHING else None
        return {
            "enabled": self.store.settings.enabled, "opened": self.opened,
            "state": self.engine.state, "connected": now - self.connected_at < 75,
            "next_check": next_check, "skipping": self.skipping,
            "microphone": self.listener.microphone, "hearing": self.listener.ok and self.ears.ready,
            "testing": testing, "level": self.listener.level if testing else 0.0,
            "heard": self.heard if testing else None, "problem": self.ears.failed,
            "playing": (lambda p: {"show": p.show, "episode": p.episode} if p and p.playing else None)(self.engine.playback),
        }  # fmt: skip

    def state(self) -> dict:
        with self.store.lock:
            history = list(self.store.history[-120:])
        return {
            **self.live(), "settings": asdict(self.store.settings), "history": history,
            "learned": learn.estimate(history), "first": self.first_minutes(), "startup": startup.enabled(),
            "folder": str(HOME), "extension": str(browsers.EXTENSION_FOLDER.resolve()),
            "welcomed": (HOME / "welcomed").exists(),
        }  # fmt: skip

    def nights_csv(self) -> tuple[bytes, str]:
        out = io.StringIO()
        columns = ["shutdown", "reason", "practice", "started", "awake", "asked", "answered", "show", "episode", "position"]
        writer = csv.DictWriter(out, columns, extrasaction="ignore")
        writer.writeheader()
        with self.store.lock:
            writer.writerows(self.store.history)
        return out.getvalue().encode("utf-8-sig"), "text/csv; charset=utf-8"
