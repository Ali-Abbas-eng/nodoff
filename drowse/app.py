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
from dataclasses import asdict
from datetime import datetime, timedelta

from . import browsers, native, sleep, windows
from . import engine as e
from .audio import Listener, microphones
from .config import FLOW, HOME, PORT, Store, read_json, write_json
from .diary import ASLEEP_REASONS, Diary
from .overlay import Overlay
from .server import serve
from .speech import Ears

log = logging.getLogger(__name__)

TRIAL_SECONDS = 30
MIC_TEST_SECONDS = 90
FADE_FROM, FADE_OVER, FADE_TO = 0.2, 0.5, 0.35  # from this chance you're asleep, over this much more, down to this
MODEL_FILE = "sleep-model.json"
UNDO_TEXT = {
    "said_no": "Good night. Shutting down",
    "asked": "Shutting down",
    "after_episode": "Episode over. Shutting down",
}


class App:
    def __init__(self, store: Store | None = None, port: int = PORT):
        self.store = store or Store()
        self.diary = Diary(self.store.home / "sleep.db")
        self.brain = sleep.Brain(self.load_model())
        self.view = self.sleep_view(self.brain.model)
        self.engine = e.Engine(self.store.settings, self.brain, save=self.store.save_settings, room=self.room_minute)
        self.extension_version = json.loads(browsers.EXTENSION_FOLDER.joinpath("manifest.json").read_text())["version"]
        self.mic_test_until = 0.0
        self.heard: dict | None = None  # the last thing heard during a microphone test
        self.events: queue.Queue = queue.Queue()
        self.port = port
        self.page = ""  # which tab or player is reporting
        self.connected_at = float("-inf")
        self.was_listening = False
        self.staying_on = False
        self.trial_state = ""  # "", "loading" or "asking"
        self.trial_since = 0.0
        self.notice = ("", 0.0)
        self.last_refresh = 0.0
        self.duck: float | None = None
        self.off = False
        self.saved_shutdown = False
        self.opened = 0  # counts requests to see the window, so an open one goes to its first page
        self.fitting = threading.Lock()

        self.root = tk.Tk()
        self.root.withdraw()
        self.overlay = Overlay(self.root)
        self.input = windows.InputWatcher()
        self.ears = Ears(lambda intent, said, info: self.post(self.engine_heard, intent, said, info))
        self.listener = Listener(self.ears.hear, lambda: self.store.settings.microphone)
        self.server = serve(self, port)
        threading.Thread(target=self.learn, args=(True,), daemon=True, name="learn").start()
        if native.should_register():
            threading.Thread(target=self.register_host, daemon=True, name="host").start()

    # --- plumbing ---

    def post(self, call, *args) -> None:
        self.events.put((call, args))

    def run(self) -> None:
        self.root.after(100, self.loop)
        self.root.mainloop()

    def quit(self) -> None:
        self.off = True
        windows.stay_on(False)
        self.listener.stop()
        self.ears.unload()
        self.keep_sessions(wait=True)
        self.server.shutdown()
        self.root.destroy()

    def switch(self, on: bool) -> None:
        """Sleep mode on or off, for tonight. After that, the hours decide again."""
        self.post(self.engine.switch, on, datetime.now())

    def open_window(self, page: str = "") -> None:
        self.opened += 1  # the Drowse app shows its window; open settings pages go to their first page

    def loop(self) -> None:
        try:
            while not self.events.empty():
                call, args = self.events.get()
                call(*args)
            if not self.off:
                self.step()
                self.keep_sessions()
        except Exception:
            log.exception("main loop")  # one bad moment must not stop the shutdown later
        if not self.off:
            self.root.after(100, self.loop)

    # --- learning ---

    def load_model(self) -> sleep.Model:
        saved = read_json(self.store.home / MODEL_FILE, None)
        if saved:
            try:
                return sleep.Model.from_json(saved)
            except (KeyError, TypeError, ValueError):
                log.warning("the saved sleep model doesn't fit; starting from scratch")
        return sleep.Model()

    @staticmethod
    def register_host() -> None:
        """So the extension's "switch to the app?" can start Drowse."""
        try:
            native.register()
        except Exception:
            log.exception("could not tell the browsers about Drowse")

    def learn(self, starting: bool = False) -> None:
        """Fit the model to every session so far. Runs in a thread of its own."""
        with self.fitting:
            try:
                if starting:
                    with self.store.lock:
                        history = list(self.store.history)
                    self.diary.import_legacy(history)
                    slept = self.diary.last_sleep()
                    if slept:
                        self.post(self.remember_sleep, slept)
                records = self.diary.records()
                if not records:
                    return
                model = sleep.fit(records, self.diary.answers())
                write_json(self.store.home / MODEL_FILE, model.to_json())
                self.post(self.use_model, model, self.sleep_view(model))
                log.info("learned from %d sessions", model.sessions)
            except Exception:
                log.exception("learning failed; keeping the model as it was")

    def remember_sleep(self, slept: datetime) -> None:
        if not self.brain.slept_at or slept > self.brain.slept_at:
            self.brain.slept_at = slept

    def use_model(self, model: sleep.Model, view: dict) -> None:
        self.brain.model, self.view = model, view  # a session running now keeps the one it started with

    @staticmethod
    def sleep_view(model: sleep.Model) -> dict:
        return {"curve": model.curve(), "explain": model.explain()}

    def keep_sessions(self, wait: bool = False) -> None:
        """Store finished sessions, then learn from them."""
        if not self.engine.finished:
            return
        sessions, self.engine.finished = self.engine.finished, []

        def save():
            for session in sessions:
                try:
                    self.diary.save(session)
                except Exception:
                    log.exception("could not keep a session")
            if not wait:
                self.learn()

        if wait:
            save()
        else:
            threading.Thread(target=save, daemon=True, name="keep").start()

    def room_minute(self):
        return self.listener.take_minute()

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
        # then a key or the mouse answers.
        effect = self.engine.tick(now, wall, self.listener.ok, hearing)
        if self.trial_state == "asking" and (effect or not self.engine.asking):
            self.trial_state = ""
            self.engine.reset_session()
            self.say("Practice: the PC would shut down now" if effect else "Practice: you are awake, so nothing happens")
        elif effect:
            self.fell_asleep(effect.reason)
        elif not self.engine.asking and self.engine.state != e.BLIND:
            self.saved_shutdown = False

        self.prepare(now, wall)
        self.duck = self.volume()
        self.draw(now, hearing)

    def volume(self) -> float | None:
        """How much to turn the show down: during a check, and as you seem to drift off if wanted."""
        if self.engine.asking:
            return self.store.settings.duck_volume
        chance = self.engine.asleep_chance
        if self.store.settings.fade and self.engine.state == e.WATCHING and chance is not None:
            share = min(1.0, max(0.0, (chance - FADE_FROM) / FADE_OVER))
            if share > 0:
                return round(1 - (1 - FADE_TO) * share, 2)
        return None

    def listening_for_switch(self, now: float, wall: datetime) -> bool:
        """Sleep mode is off but something plays: listen, only for "sleep mode on"."""
        s, playback = self.store.settings, self.engine.playback
        fresh = now - self.engine.last_report < e.LOST_AFTER
        return bool(s.voice_switch and playback and playback.playing and fresh and not e.sleep_mode_on(s, wall))

    def prepare(self, now: float, wall: datetime) -> None:
        """Have the microphone and the model ready while on duty, and only then."""
        testing = now < self.mic_test_until
        listen = self.engine.on_duty or self.trial_state == "loading" or testing or self.listening_for_switch(now, wall)
        if listen != self.was_listening:
            self.was_listening = listen
            if listen:
                self.listener.start()
                self.ears.load()
                self.last_refresh = now
            else:
                self.listener.stop()
                self.ears.unload()
        if self.engine.on_duty != self.staying_on:
            self.staying_on = self.engine.on_duty
            windows.stay_on(self.staying_on)
        # Just before asking, see whether the headset was put on or taken off.
        due = self.engine.next_check - now
        if self.engine.state == e.WATCHING and 0 < due < 15 and now - self.last_refresh > 30:
            self.last_refresh = now
            self.listener.refresh()

    def draw(self, now: float, hearing: bool) -> None:
        left = max(0, math.ceil(self.engine.bar_end - now))
        if self.engine.state == e.CHECKING:
            if not hearing:
                hint = "Press any key or move the mouse"
            elif self.engine.waiting_for_voice(now):
                hint = "Only your voice answers: say yes"
            else:
                hint = "Say yes"
            self.overlay.show("Still watching?", hint, self.engine.progress(now))
        elif self.engine.state == e.UNDO:
            text = UNDO_TEXT.get(self.engine.undo_reason, "Shutting down")
            self.overlay.show(f"{text} in {left}", "Say stop to cancel" if hearing else "Say stop, or press any key", self.engine.progress(now))
        elif self.trial_state == "loading":
            self.overlay.show("Getting ready to listen", "The first time can take a minute", None)
        elif now < self.notice[1]:
            self.overlay.show(self.notice[0], "", None)
        else:
            self.overlay.hide()

    def say(self, text: str, seconds: float = 4) -> None:
        self.notice = (text, time.monotonic() + seconds)

    # --- what happens ---

    def engine_heard(self, intent, said: str, info: dict | None = None) -> None:
        now, wall = time.monotonic(), datetime.now()
        if now < self.mic_test_until:
            # Words are kept only for the test screen, in memory, and only until the next ones.
            self.heard = {"kind": intent.kind if intent else "", "said": said, "at": time.time()}
            return  # a test is not an answer
        if not intent:
            return
        was_on = e.sleep_mode_on(self.store.settings, wall)
        self.engine.heard(intent, now, wall, info)
        is_on = e.sleep_mode_on(self.store.settings, wall)
        if was_on != is_on:
            self.say("Sleep mode on for tonight" if is_on else "Sleep mode off for tonight: no limits")

    def start_trial(self) -> None:
        if not self.trial_state and not self.engine.asking:
            self.trial_state, self.trial_since = "loading", time.monotonic()

    def fell_asleep(self, reason: str) -> None:
        log.info("shutting down: %s", reason)
        practice = self.store.settings.practice
        if not self.saved_shutdown:
            self.save_night(reason, practice)
            self.keep_sessions(wait=True)  # before the power goes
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
            session = engine.finished[-1] if engine.finished else None
            onset = session.onset if session and session.onset and reason in ASLEEP_REASONS else None
            at = lambda minute: stamp(engine.started_at + timedelta(minutes=minute)) if minute is not None and engine.started_at else None  # noqa: E731
            self.store.add_night({
                "shutdown": stamp(now), "reason": reason, "practice": practice,
                "started": stamp(engine.started_at), "awake": stamp(engine.awake_at), "asked": stamp(engine.asked_at),
                "answered": engine.checks_answered,
                "show": mark["show"] if mark else playing.show if playing else "",
                "episode": mark["episode"] if mark else playing.episode if playing else "",
                "position": mark["position"] if mark else None,
                "onset": at(onset[1]) if onset else None, "onset_low": at(onset[0]) if onset else None,
                "onset_high": at(onset[2]) if onset else None, "nap": bool(session and session.nap > 0.05),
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
            "flow": {name: getattr(self.store.settings, name) for name in FLOW},
        }  # fmt: skip

    def reported(self, playback, page: str) -> None:
        now = self.connected_at = time.monotonic()
        # With two tabs open, one that is playing beats one that is not.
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
        """What the extension may call, what the Drowse window may call, and what it may read."""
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
        body = {k: v for k, v in body.items() if k not in ("tonight", "tonight_until")}  # the switch has its own route
        self.store.save_settings(body)
        return asdict(self.store.settings)

    def on_clear(self, _body: dict) -> dict:
        self.store.clear_history()
        self.diary.clear()
        model = sleep.Model()
        self.post(self.use_model, model, self.sleep_view(model))
        return {}

    def on_trial(self, _body: dict) -> dict:
        self.post(self.start_trial)
        return {}

    def on_tonight(self, _body: dict) -> dict:
        """Take back "stop asking tonight"."""
        self.switch(True)
        return {}

    def on_switch(self, body: dict) -> dict:
        if not isinstance(body["on"], bool):
            raise ValueError("on must be true or false")
        self.switch(body["on"])
        return {"on": body["on"]}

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
        now, wall = time.monotonic(), datetime.now()
        s = self.store.settings
        testing = now < self.mic_test_until
        engine = self.engine
        active, switch = e.sleep_mode_on(s, wall), e.switched(s, wall)
        next_check = max(0.0, engine.next_check - now) if engine.state == e.WATCHING and not engine.after_episode else None
        return {
            "active": active, "enabled": active, "tonight": switch, "until": s.tonight_until if switch else "",
            "in_hours": e.in_night(s, wall), "scheduled": s.scheduled,
            "ends": e.tonight_ends(s, wall).isoformat(timespec="minutes"),
            "starts": e.next_start(s, wall).isoformat(timespec="minutes"), "opened": self.opened,
            "state": engine.state, "connected": now - self.connected_at < 75,
            "next_check": next_check, "asleep_chance": engine.asleep_chance if engine.on_duty else None,
            "skipping": switch == "off", "listening": self.was_listening,
            "for_switch": self.listening_for_switch(now, wall) and not engine.on_duty,
            "microphone": self.listener.microphone, "hearing": self.listener.ok and self.ears.ready,
            "testing": testing, "level": self.listener.level if testing else 0.0,
            "heard": self.heard if testing else None, "problem": self.ears.failed,
            "playing": (lambda p: {"show": p.show, "episode": p.episode} if p and p.playing else None)(engine.playback),
        }  # fmt: skip

    def state(self) -> dict:
        with self.store.lock:
            history = list(self.store.history[-120:])
        return {
            **self.live(), "settings": asdict(self.store.settings), "history": history,
            "sleep": {**self.view, "nights": nights(history)},
            "folder": str(HOME), "extension": str(browsers.EXTENSION_FOLDER.resolve()),
            "welcomed": (HOME / "welcomed").exists(), "bookmarks": self.bookmarks(),
        }  # fmt: skip

    def bookmarks(self) -> list[dict]:
        """Where you fell asleep, newest first, for the Drowse app's overview."""
        with self.store.lock:
            marks = [{k: v for k, v in m.items() if k != "page"} for m in self.store.bookmarks.values()]
        return sorted(marks, key=lambda m: m.get("saved") or "", reverse=True)

    def nights_csv(self) -> tuple[bytes, str]:
        out = io.StringIO()
        columns = ["shutdown", "reason", "practice", "started", "awake", "asked", "onset", "onset_low", "onset_high",
                   "nap", "answered", "show", "episode", "position"]  # fmt: skip
        writer = csv.DictWriter(out, columns, extrasaction="ignore")
        writer.writeheader()
        with self.store.lock:
            writer.writerows(self.store.history)
        return out.getvalue().encode("utf-8-sig"), "text/csv; charset=utf-8"


def nights(history: list[dict]) -> list[dict]:
    """Nights you fell asleep, for the chart: minutes after you started watching, oldest first."""
    found = []
    for night in history:
        if night.get("reason") not in ASLEEP_REASONS:
            continue
        try:
            started = datetime.fromisoformat(night["started"])
            low = (datetime.fromisoformat(night["awake"]) - started).total_seconds() / 60
            high = (datetime.fromisoformat(night["asked"]) - started).total_seconds() / 60
        except (KeyError, TypeError, ValueError):
            continue
        onset = None
        if night.get("onset"):
            try:
                onset = (datetime.fromisoformat(night["onset"]) - started).total_seconds() / 60
            except ValueError:
                onset = None
        if 0 <= low <= high <= 600:
            found.append({
                "date": night["shutdown"], "from": round(low, 1), "to": round(high, 1),
                "onset": round(onset, 1) if onset is not None else None,
                "started": night["started"], "show": night.get("show", ""), "nap": bool(night.get("nap")),
            })  # fmt: skip
    return found[-30:]
