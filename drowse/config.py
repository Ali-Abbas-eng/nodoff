"""Settings and file locations. Everything lives in %LOCALAPPDATA%\\Drowse."""

import json
import os
import threading
from dataclasses import asdict, dataclass, fields
from datetime import datetime
from pathlib import Path

HOME = Path(os.environ.get("DROWSE_HOME") or Path(os.environ.get("LOCALAPPDATA", ".")) / "Drowse")
PORT = int(os.environ.get("DROWSE_PORT", "47615"))


FLOW = ("still_here", "skip_intro", "next_episode")  # Netflix buttons to press for the user


CATCH = ("fast", "balanced", "gentle")  # how quickly to catch sleep; see sleep.rule


@dataclass
class Settings:
    # When sleep mode is on: during these hours, unless switched for tonight (`tonight` until `tonight_until`).
    scheduled: bool = True  # False: only on the nights it is switched on
    tonight: str = ""  # "", "on" or "off"
    tonight_until: str = ""  # ISO time the switch for tonight runs out
    catch: str = "balanced"
    longest_gap_min: int = 45  # never longer than this without a sign that you are awake
    voice_switch: bool = True  # listen for "sleep mode on" while it is off and something plays
    bar_seconds: int = 120
    night_start: str = "21:00"
    night_end: str = "06:00"
    undo_seconds: int = 10
    duck_volume: float = 0.6
    # What to do at check time if no microphone works:
    # "shutdown" (no message), "check" (answer by mouse/keyboard) or "skip".
    no_mic: str = "shutdown"
    # "auto" prefers a headset that is switched on. Otherwise part of a device name.
    microphone: str = "auto"
    practice: bool = False
    fade: bool = False  # lower the volume slowly once you seem to be asleep
    youtube: bool = True
    still_here: bool = True
    skip_intro: bool = True
    next_episode: bool = True

    LIMITS = {
        "longest_gap_min": (10, 180),
        "bar_seconds": (15, 600),
        "undo_seconds": (5, 60),
        "duck_volume": (0.1, 1.0),
    }

    def update(self, changes: dict) -> None:
        """Apply changes, raising ValueError before touching anything if one is bad."""
        clean = {}
        for field in fields(self):
            if field.name not in changes:
                continue
            value = changes[field.name]
            name = field.name
            if name in self.LIMITS:
                low, high = self.LIMITS[name]
                if isinstance(value, bool) or not isinstance(value, (int, float)):
                    raise ValueError(f"{name} must be a number")
                if not low <= value <= high:
                    raise ValueError(f"{name} must be between {low} and {high}")
                value = float(value) if name == "duck_volume" else int(value)
            elif name in ("night_start", "night_end"):
                parse_clock(value)
            elif name == "no_mic":
                if value not in ("shutdown", "check", "skip"):
                    raise ValueError("no_mic must be shutdown, check or skip")
            elif name == "catch":
                if value not in CATCH:
                    raise ValueError("catch must be fast, balanced or gentle")
            elif name == "tonight":
                if value not in ("", "on", "off"):
                    raise ValueError("tonight must be on, off or empty")
            elif name == "tonight_until":
                if value:
                    parse_time(value)
            elif name in ("scheduled", "voice_switch", "practice", "fade", "youtube", *FLOW):
                if not isinstance(value, bool):
                    raise ValueError(f"{name} must be true or false")
            elif not isinstance(value, str) or len(value) > 200:
                raise ValueError(f"{name} must be text")
            clean[name] = value
        for name, value in clean.items():
            setattr(self, name, value)


def parse_clock(text: str) -> int:
    """'21:30' -> minutes after midnight."""
    try:
        hours, minutes = str(text).split(":")
        hours, minutes = int(hours), int(minutes)
    except ValueError:
        raise ValueError(f"not a time: {text!r}") from None
    if not (0 <= hours < 24 and 0 <= minutes < 60):
        raise ValueError(f"not a time: {text!r}")
    return hours * 60 + minutes


def parse_time(text: str) -> datetime:
    """An ISO date and time, as saved by Drowse."""
    try:
        return datetime.fromisoformat(str(text))
    except ValueError:
        raise ValueError(f"not a date and time: {text!r}") from None


def write_json(path: Path, data) -> None:
    """Write through a temporary file, so a power cut cannot leave half a file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(".tmp")
    with open(temp, "w", encoding="utf-8") as handle:
        json.dump(data, handle, indent=2, ensure_ascii=False)
        handle.flush()
        os.fsync(handle.fileno())
    os.replace(temp, path)


def read_json(path: Path, default):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


class Store:
    """Settings, resume points and night history on disk."""

    def __init__(self, home: Path = HOME):
        self.home = home
        self.lock = threading.RLock()
        self.settings = Settings()
        saved = read_json(home / "settings.json", {})
        if isinstance(saved, dict) and saved.get("enabled") is False and "scheduled" not in saved:
            saved["scheduled"] = False  # switched off in Nodoff: only on nights it's switched on
        for name, value in saved.items() if isinstance(saved, dict) else ():
            try:
                self.settings.update({name: value})
            except ValueError:
                pass  # keep the default for a setting that was edited badly
        bookmarks = read_json(home / "bookmarks.json", {})
        self.bookmarks: dict[str, dict] = bookmarks if isinstance(bookmarks, dict) else {}
        history = read_json(home / "history.json", [])
        self.history: list[dict] = history if isinstance(history, list) else []

    def save_settings(self, changes: dict) -> None:
        with self.lock:
            self.settings.update(changes)
            write_json(self.home / "settings.json", asdict(self.settings))

    def set_bookmark(self, show_id: str, bookmark: dict) -> None:
        with self.lock:
            self.bookmarks[show_id] = bookmark
            write_json(self.home / "bookmarks.json", self.bookmarks)

    def clear_bookmark(self, show_id: str) -> None:
        with self.lock:
            if self.bookmarks.pop(show_id, None) is not None:
                write_json(self.home / "bookmarks.json", self.bookmarks)

    def add_night(self, night: dict) -> None:
        with self.lock:
            self.history.append(night)
            del self.history[:-1000]
            write_json(self.home / "history.json", self.history)

    def clear_history(self) -> None:
        with self.lock:
            self.history.clear()
            write_json(self.home / "history.json", self.history)
            (self.home / "sleep-model.json").unlink(missing_ok=True)
