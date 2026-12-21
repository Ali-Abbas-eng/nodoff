"""Decides when to ask, when you are awake, and when to shut down.

No I/O here: the app feeds in events and the time, and performs the returned effects.
Times called `now` are monotonic seconds; `wall` is the local clock.
"""

from dataclasses import dataclass
from datetime import datetime, timedelta

from . import intents
from .config import Settings, parse_clock

IDLE, WATCHING, CHECKING, BLIND, UNDO = "idle", "watching", "checking", "blind", "undo"

USER_ACTION_WINDOW = 5  # a pause this soon after input was made by the user
LOST_AFTER = 20  # no report from the browser for this long means the tab is gone
CLOCK_JUMP = 60  # a gap this long between ticks means the PC was asleep


@dataclass
class Playback:
    """What the browser extension reports about the Netflix tab."""

    playing: bool
    movie_id: str = ""
    show_id: str = ""
    show: str = ""
    episode: str = ""
    position: float = 0.0
    duration: float = 0.0


@dataclass
class Effect:
    kind: str  # only "shutdown" for now
    reason: str = ""


def in_night(settings: Settings, wall: datetime) -> bool:
    start, end = parse_clock(settings.night_start), parse_clock(settings.night_end)
    minute = wall.hour * 60 + wall.minute
    if start == end:
        return True
    return start <= minute < end if start < end else (minute >= start or minute < end)


class Engine:
    def __init__(self, settings: Settings, first_minutes=None):
        self.settings = settings
        # When to ask first, in minutes. The app passes one that learns from past nights.
        self.first_minutes = first_minutes or (lambda: settings.first_check_min)
        self.state = IDLE
        self.playback: Playback | None = None  # the last time something was on a watch page
        self.last_report = float("-inf")
        self.last_input = float("-inf")
        self.last_tick: float | None = None
        self.left_page = False
        self.quiet_until: datetime | None = None
        self.reset_session()

    def reset_session(self) -> None:
        self.state = IDLE
        self.next_check = 0.0
        self.wait = 0.0
        self.bar_start = self.bar_end = 0.0
        self.extended = False
        self.after_episode = ""  # movie id to finish, when asked to stop after it
        self.after_deadline = 0.0
        self.held_since: float | None = None
        self.stopped_at: float | None = None
        self.stopped_by_user = False
        self.mark: dict | None = None
        self.undo_reason = ""
        self.awake_at: datetime | None = None
        self.started_at: datetime | None = None
        self.asked_at: datetime | None = None
        self.checks_answered = 0

    # --- what the rest of the app asks ---

    @property
    def on_duty(self) -> bool:
        return self.state != IDLE

    @property
    def asking(self) -> bool:
        return self.state in (CHECKING, UNDO)

    def progress(self, now: float) -> float:
        span = self.bar_end - self.bar_start
        return min(1.0, max(0.0, (now - self.bar_start) / span)) if span else 0.0

    # --- events ---

    def report(self, playback: Playback | None, now: float) -> None:
        """Called about once a second while Netflix is open. None: not on a watch page."""
        self.last_report = now
        self.left_page = playback is None
        if playback is None:
            if self.playback:
                self.playback.playing = False
            return
        if self.after_episode and self.state == WATCHING and playback.movie_id != self.after_episode:
            self._start_undo("after_episode", now)
        self.playback = playback

    def user_input(self, now: float, wall: datetime) -> None:
        """Mouse or keyboard activity."""
        self.last_input = now
        if self.asking:
            if now - self.bar_start > 0.5:
                self._awake(now, wall)
        elif self.state in (WATCHING, BLIND) and not self.after_episode:
            self.state = WATCHING
            self.awake_at = wall
            self.next_check = now + self.wait

    def heard(self, intent: intents.Intent, now: float, wall: datetime) -> None:
        kind = intent.kind
        if self.state == UNDO:
            # Any sign of life other than agreeing cancels the countdown.
            if kind in (intents.AWAKE, intents.CANCEL):
                self._awake(now, wall)
            elif kind in (intents.SNOOZE, intents.AFTER_EPISODE, intents.STOP_TONIGHT):
                self._command(intent, now, wall)
            return
        if kind == intents.SHUTDOWN_NOW and self.on_duty:
            if self.state != CHECKING:
                self._mark(wall)
            self._start_undo("asked", now, keep_mark=True)
            return
        if self.state != CHECKING:
            return  # outside a check, only "shut down" means anything
        if kind == intents.AWAKE:
            self._awake(now, wall)
        elif kind == intents.ASLEEP:
            self._start_undo("said_no", now, keep_mark=True)
        elif kind in (intents.SNOOZE, intents.AFTER_EPISODE, intents.STOP_TONIGHT):
            self._command(intent, now, wall)
        elif not self.extended:
            self.extended = True
            self.bar_end += 60

    def tick(self, now: float, wall: datetime, mic_ok: bool) -> Effect | None:
        jumped = self.last_tick is not None and now - self.last_tick > CLOCK_JUMP
        self.last_tick = now
        if jumped and self.on_duty:
            self.reset_session()  # the PC was asleep, so whoever woke it is awake

        if self.state == IDLE:
            if self._may_start(now, wall):
                self.reset_session()
                self.state = WATCHING
                self.wait = self.first_minutes() * 60
                self.next_check = now + self.wait
                self.awake_at = self.started_at = wall
            return None

        if self.state == UNDO:
            return Effect("shutdown", self.undo_reason) if now >= self.bar_end else None
        if self.state == CHECKING:
            return Effect("shutdown", "no_answer") if now >= self.bar_end else None

        if not in_night(self.settings, wall):
            self.reset_session()
            return None

        if self._held_by_user(now):
            if self.held_since is None:
                self.held_since = now
            if (self.left_page or now - self.last_report > LOST_AFTER) and now - self.held_since > 60:
                self.reset_session()  # they closed Netflix themselves
            return None
        if self.held_since is not None:
            paused = now - self.held_since
            self.next_check += paused
            self.bar_end += paused
            self.after_deadline += paused
            self.held_since = None

        if self.state == BLIND:
            if mic_ok:
                self.state = WATCHING  # the microphone came back, so ask properly
            else:
                return Effect("shutdown", "no_microphone") if now >= self.bar_end else None

        if self.after_episode:
            if now >= self.after_deadline:
                self._start_undo("after_episode", now)
            return None

        if now >= self.next_check:
            self._mark(wall)
            self.bar_start, self.bar_end = now, now + self.settings.bar_seconds
            self.extended = False
            if mic_ok or self.settings.no_mic == "check":
                self.state = CHECKING
            elif self.settings.no_mic == "shutdown":
                self.state = BLIND
            else:
                self.next_check = now + self.wait
        return None

    def trial(self, now: float, wall: datetime, seconds: int) -> None:
        """Ask right now, so the user can see and try it."""
        self.state = CHECKING
        self.asked_at = wall
        self.extended = False
        self.bar_start, self.bar_end = now, now + seconds

    # --- internals ---

    def _may_start(self, now: float, wall: datetime) -> bool:
        if not self.settings.enabled or (self.quiet_until and wall < self.quiet_until):
            return False
        self.quiet_until = None
        fresh = now - self.last_report < LOST_AFTER
        return bool(self.playback and self.playback.playing and fresh and in_night(self.settings, wall))

    def _held_by_user(self, now: float) -> bool:
        """True when the user stopped the video.

        Netflix also stops by itself (its own "are you still watching?", the end of a
        series, a network error). That must not stop the clock, or the PC stays on all night.
        """
        lost = now - self.last_report >= LOST_AFTER
        if self.playback and self.playback.playing and not lost:
            self.stopped_at = None
            return False
        if self.stopped_at is None:
            self.stopped_at = self.last_report if lost else now
            self.stopped_by_user = False
        # Input right around the stop caused it. Once Netflix is off screen, any later
        # input also means somebody is up and has moved on to something else.
        around = abs(self.stopped_at - self.last_input) <= USER_ACTION_WINDOW
        if around or ((lost or self.left_page) and self.last_input > self.stopped_at):
            self.stopped_by_user = True
        return self.stopped_by_user

    def _mark(self, wall: datetime) -> None:
        self.asked_at = wall
        if self.playback and self.playback.movie_id:
            p = self.playback
            self.mark = {
                "show_id": p.show_id or p.movie_id,
                "movie_id": p.movie_id,
                "show": p.show,
                "episode": p.episode,
                "position": round(p.position, 1),
            }

    def _awake(self, now: float, wall: datetime) -> None:
        self.state = WATCHING
        self.checks_answered += 1
        self.awake_at = wall
        self.after_episode = ""
        self.mark = None
        self.held_since = None
        self.wait = self.settings.interval_min * 60
        self.next_check = now + self.wait

    def _command(self, intent: intents.Intent, now: float, wall: datetime) -> None:
        self._awake(now, wall)
        if intent.kind == intents.SNOOZE:
            self.wait = intent.minutes * 60
            self.next_check = now + self.wait
        elif intent.kind == intents.AFTER_EPISODE and self.playback:
            self.after_episode = self.playback.movie_id
            left = max(0.0, self.playback.duration - self.playback.position)
            # Normally Netflix moving on ends this. The deadline covers it just stopping.
            self.after_deadline = now + left + 30
        elif intent.kind == intents.STOP_TONIGHT:
            self.skip_tonight(wall)

    def skip_tonight(self, wall: datetime) -> None:
        """No checks until the night is over."""
        end = parse_clock(self.settings.night_end)
        until = wall.replace(hour=end // 60, minute=end % 60, second=0, microsecond=0)
        self.reset_session()
        self.quiet_until = until if until > wall else until + timedelta(days=1)

    def resume_tonight(self) -> None:
        self.quiet_until = None

    def _start_undo(self, reason: str, now: float, keep_mark: bool = False) -> None:
        if not keep_mark:
            self.mark = None
        self.state = UNDO
        self.undo_reason = reason
        self.bar_start, self.bar_end = now, now + self.settings.undo_seconds
