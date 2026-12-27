"""Finished sessions, kept to learn from: a few numbers per minute, never sound or words.

Stored in SQLite in Drowse's own folder. Nights from Nodoff (history.json) are read once, with
only their times known.
"""

import logging
import sqlite3
import threading
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from . import sleep

log = logging.getLogger(__name__)

KEEP = 400  # sessions
SCHEMA = """
CREATE TABLE IF NOT EXISTS sessions (
  id TEXT PRIMARY KEY, started TEXT NOT NULL, ended TEXT, outcome TEXT NOT NULL, reason TEXT,
  last_awake INTEGER NOT NULL, detected INTEGER NOT NULL, onset REAL, onset_low REAL, onset_high REAL,
  nap REAL NOT NULL, weekend REAL NOT NULL, show TEXT, episode TEXT, practice INTEGER, legacy INTEGER DEFAULT 0
);
CREATE TABLE IF NOT EXISTS minutes (
  session TEXT NOT NULL, t INTEGER NOT NULL, wall TEXT NOT NULL, input INTEGER, speech INTEGER,
  activity REAL, breath REAL, answered INTEGER, checking INTEGER, observed INTEGER,
  slow REAL, quiet REAL, unclear REAL, PRIMARY KEY (session, t)
);
CREATE TABLE IF NOT EXISTS answers (
  session TEXT NOT NULL, t INTEGER NOT NULL, at TEXT NOT NULL, latency REAL, level REAL, confidence REAL
);
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT);
"""
ASLEEP_REASONS = {"no_answer", "no_microphone"}
EVENT_REASONS = {"said_no", "asked", "after_episode"}


@dataclass
class SessionLog:
    """A session while it runs, and how it ended."""

    id: str
    started: datetime
    nap: float
    weekend: float
    rows: list = field(default_factory=list)  # sleep.Minute
    answers: list = field(default_factory=list)  # (minute, at, latency, level, confidence)
    snapshots: list = field(default_factory=list)  # what was playing at the end of each minute
    start_snapshot: object = None
    ended: datetime | None = None
    outcome: str = ""
    reason: str = ""
    last_awake: int = -1
    detected: int = 0
    onset: tuple | None = None  # (early, likely, late) minute you fell asleep
    show: str = ""
    episode: str = ""
    practice: bool = False


class Diary:
    def __init__(self, path: Path):
        self.path = path
        self.lock = threading.Lock()
        path.parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as db:
            db.executescript(SCHEMA)

    def _connect(self) -> sqlite3.Connection:
        return sqlite3.connect(self.path, timeout=10)

    def save(self, session: SessionLog) -> None:
        onset = session.onset or (None, None, None)
        with self.lock, self._connect() as db:
            db.execute(
                "INSERT OR REPLACE INTO sessions VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,0)",
                (session.id, session.started.isoformat(timespec="seconds"),
                 session.ended.isoformat(timespec="seconds") if session.ended else None, session.outcome, session.reason,
                 session.last_awake, session.detected, onset[1], onset[0], onset[2], session.nap, session.weekend,
                 session.show, session.episode, int(session.practice)),
            )  # fmt: skip
            db.executemany(
                "INSERT OR REPLACE INTO minutes VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                [(session.id, r.t, r.wall.isoformat(timespec="seconds"), int(r.input), r.speech, r.activity, r.breath,
                  int(r.answered), int(r.checking), int(r.observed), r.slow, r.quiet, r.unclear) for r in session.rows],
            )  # fmt: skip
            db.executemany(
                "INSERT INTO answers VALUES (?,?,?,?,?,?)",
                [(session.id, t, at, latency, level, confidence) for t, at, latency, level, confidence in session.answers],
            )
            self._trim(db)

    def _trim(self, db) -> None:
        old = [row[0] for row in db.execute("SELECT id FROM sessions ORDER BY started DESC LIMIT -1 OFFSET ?", (KEEP,))]
        for table, column in (("minutes", "session"), ("answers", "session"), ("sessions", "id")):
            db.executemany(f"DELETE FROM {table} WHERE {column} = ?", [(i,) for i in old])

    def records(self, limit: int = 250) -> list[sleep.Record]:
        """Finished sessions for fitting, oldest first."""
        with self.lock, self._connect() as db:
            sessions = db.execute(
                "SELECT id, started, outcome, last_awake, detected, nap, weekend, legacy FROM sessions ORDER BY started DESC LIMIT ?", (limit,)
            ).fetchall()
            minutes = {}
            for sid, *_ in sessions:
                minutes[sid] = db.execute(
                    "SELECT t, wall, input, speech, activity, breath, answered, checking, observed, slow, quiet, unclear "
                    "FROM minutes WHERE session = ? ORDER BY t", (sid,)
                ).fetchall()  # fmt: skip
        found = []
        for sid, started, outcome, last_awake, detected, nap, weekend, legacy in reversed(sessions):
            rows = [
                sleep.Minute(t=t, wall=datetime.fromisoformat(wall), input=bool(i), speech=sp, activity=a, breath=b,
                             answered=bool(an), checking=bool(c), observed=bool(o), slow=s or 0.0, quiet=q or 0.0, unclear=u or 0.0)
                for t, wall, i, sp, a, b, an, c, o, s, q, u in minutes[sid]
            ]  # fmt: skip
            if rows:
                weight = sleep.LEGACY if legacy else 1.0
                found.append(sleep.record(rows, outcome, last_awake, detected, nap, weekend, weight, started))
        return found

    def answers(self, limit: int = 300) -> list[tuple[float, float, float]]:
        with self.lock, self._connect() as db:
            rows = db.execute(
                "SELECT latency, level, confidence FROM answers WHERE latency IS NOT NULL ORDER BY at DESC LIMIT ?", (limit,)
            ).fetchall()
        return [tuple(r) for r in rows if None not in r]

    def last_sleep(self) -> datetime | None:
        """When you last fell asleep, or said good night."""
        with self.lock, self._connect() as db:
            row = db.execute(
                "SELECT ended FROM sessions WHERE outcome IN ('asleep', 'event') AND ended IS NOT NULL ORDER BY ended DESC LIMIT 1"
            ).fetchone()
        return datetime.fromisoformat(row[0]) if row else None

    def count(self) -> int:
        with self.lock, self._connect() as db:
            return db.execute("SELECT COUNT(*) FROM sessions").fetchone()[0]

    def clear(self) -> None:
        with self.lock, self._connect() as db:
            for table in ("minutes", "answers", "sessions"):
                db.execute(f"DELETE FROM {table}")
            db.execute("INSERT OR REPLACE INTO meta VALUES ('legacy', 'done')")

    def import_legacy(self, history: list[dict]) -> int:
        """Nights recorded by Nodoff: only their times are known. Read once."""
        with self.lock, self._connect() as db:
            if db.execute("SELECT value FROM meta WHERE key = 'legacy'").fetchone():
                return 0
            added = 0
            for i, night in enumerate(history):
                session = _from_night(night, i)
                if session is None:
                    continue
                db.execute(
                    "INSERT OR IGNORE INTO sessions VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,1)",
                    (session.id, session.started.isoformat(timespec="seconds"), session.ended.isoformat(timespec="seconds"),
                     session.outcome, session.reason, session.last_awake, session.detected, None, None, None,
                     session.nap, session.weekend, night.get("show", ""), night.get("episode", ""), int(bool(night.get("practice")))),
                )  # fmt: skip
                db.executemany(
                    "INSERT OR IGNORE INTO minutes VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    [(session.id, r.t, r.wall.isoformat(timespec="seconds"), 0, None, None, None, 0, 0, 0, 0.0, 0.0, 0.0) for r in session.rows],
                )
                added += 1
            db.execute("INSERT OR REPLACE INTO meta VALUES ('legacy', 'done')")
        if added:
            log.info("learned from %d nights recorded before", added)
        return added


def _from_night(night: dict, index: int) -> SessionLog | None:
    from datetime import timedelta

    try:
        started = datetime.fromisoformat(night["started"])
        ended = datetime.fromisoformat(night["shutdown"])
        awake = datetime.fromisoformat(night["awake"]) if night.get("awake") else started
    except (KeyError, TypeError, ValueError):
        return None
    reason = night.get("reason", "")
    minute = lambda when: int((when - started).total_seconds() // 60)  # noqa: E731
    if reason in ASLEEP_REASONS:
        try:
            asked = datetime.fromisoformat(night["asked"])
        except (KeyError, TypeError, ValueError):
            return None
        outcome, detected = "asleep", minute(asked)
    elif reason in EVENT_REASONS:
        outcome, detected = "event", minute(ended)
    else:
        return None
    if not 3 <= detected <= 600:
        return None  # tests with a one-minute check, or a clock that jumped
    total = max(detected, minute(ended)) + 1
    rows = [sleep.Minute(t=t, wall=started + timedelta(minutes=t + 1), observed=False) for t in range(total)]
    last_awake = min(detected - 1, minute(awake)) if outcome == "asleep" else detected - 1
    return SessionLog(
        id=f"nodoff-{index}-{started:%Y%m%d%H%M}", started=started, nap=0.0, weekend=sleep.weekend(started),
        rows=rows, ended=ended, outcome=outcome, reason=reason, last_awake=last_awake, detected=detected,
    )  # fmt: skip
