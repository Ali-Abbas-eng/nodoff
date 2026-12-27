"""Decides when to ask, when you are awake, and when to shut down.

No I/O here: the app feeds in events and the time, and performs the returned effects.
Times called `now` are monotonic seconds; `wall` is the local clock.

When to ask comes from sleep.Belief, what Drowse believes about whether and since when you have been
asleep. Only your voice answers a check. The mouse and keyboard still tell it you are awake: they
push the next check later, and while you use them a check never runs out; it waits for your voice.
If voice recognition can't work, the mouse and keyboard answer instead.
"""

import uuid
from copy import copy
from dataclasses import dataclass
from datetime import datetime, time, timedelta

from . import intents, sleep
from .config import Settings, parse_clock, parse_time
from .diary import ASLEEP_REASONS, SessionLog

IDLE, WATCHING, CHECKING, BLIND, UNDO = "idle", "watching", "checking", "blind", "undo"

USER_ACTION_WINDOW = 5  # a pause this soon after input was made by the user
LOST_AFTER = 20  # no report from the browser for this long means the tab is gone
CLOCK_JUMP = 60  # a gap this long between ticks means the PC was asleep
INPUT_GRACE = 30  # a check never runs out sooner than this after the mouse or keyboard was used
ONSET_QUANTILE = 0.3  # resume a little before the likeliest moment you fell asleep, so you miss nothing


@dataclass
class Playback:
    """What the browser extension, or the app's own player, reports."""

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
    session: SessionLog | None = None  # the session that ended, to keep


def in_night(settings: Settings, wall: datetime) -> bool:
    start, end = parse_clock(settings.night_start), parse_clock(settings.night_end)
    minute = wall.hour * 60 + wall.minute
    if start == end:
        return True
    return start <= minute < end if start < end else (minute >= start or minute < end)


def _next(wall: datetime, minutes: int, after: datetime) -> datetime:
    day = datetime.combine(wall.date(), time()) + timedelta(minutes=minutes)
    for k in range(-1, 4):
        when = day + timedelta(days=k)
        if when > after:
            return when
    return day + timedelta(days=4)


def tonight_ends(settings: Settings, wall: datetime) -> datetime:
    """When "tonight" is over: the end of the night that is on now, or of the coming one."""
    start, end = parse_clock(settings.night_start), parse_clock(settings.night_end)
    if in_night(settings, wall):
        return _next(wall, end, wall)
    return _next(wall, end, _next(wall, start, wall))


def next_start(settings: Settings, wall: datetime) -> datetime:
    """When the hours next begin."""
    return _next(wall, parse_clock(settings.night_start), wall)


def switched(settings: Settings, wall: datetime) -> str:
    """"on" or "off" while switched for tonight, else ""."""
    if settings.tonight and settings.tonight_until:
        try:
            if wall < parse_time(settings.tonight_until):
                return settings.tonight
        except ValueError:
            pass
    return ""


def sleep_mode_on(settings: Settings, wall: datetime) -> bool:
    switch = switched(settings, wall)
    if switch:
        return switch == "on"
    return settings.scheduled and in_night(settings, wall)


class Engine:
    def __init__(self, settings: Settings, brain: sleep.Brain | None = None, save=None, room=None):
        self.settings = settings
        self.brain = brain or sleep.Brain()
        self.save = save or settings.update  # how a switch for tonight is kept
        self.room = room or (lambda: None)  # sounds in the room over the last minute, or None
        self.state = IDLE
        self.playback: Playback | None = None  # the last time something was on a watch page
        self.last_report = float("-inf")
        self.last_input = float("-inf")
        self.last_tick: float | None = None
        self.left_page = False
        self.hearing = True  # whether a voice could answer right now
        self.finished: list[SessionLog] = []  # sessions that ended, for the app to keep
        self.session: SessionLog | None = None
        self.belief: sleep.Belief | None = None
        self.reset_session()

    def reset_session(self, reason: str = "") -> None:
        if self.session:
            self._finish("censored", reason or "stopped", self.last_tick)
        self.state = IDLE
        self.session = None
        self.belief = None
        self.next_check = 0.0  # when it would ask if nothing happens; for the window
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
        self.snooze_until = 0.0
        self.minute_start = 0.0
        self.minute = 0
        self.check_minute: int | None = None
        self.sure_minute = -1  # last minute you were surely awake
        self.answered_minute = -1  # last minute a check was answered (or the session started)
        self._input = self._answered = False
        self._speech = 0
        self._due = False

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

    def rule(self) -> sleep.Rule:
        s = self.settings
        return sleep.rule(s.catch, s.bar_seconds, s.longest_gap_min)

    @property
    def asleep_chance(self) -> float | None:
        return self.belief.asleep if self.belief else None

    def waiting_for_voice(self, now: float) -> bool:
        """A check is up, and the mouse or keyboard was used but can't answer it."""
        return self.state == CHECKING and self.hearing and now - self.last_input < INPUT_GRACE

    # --- events ---

    def report(self, playback: Playback | None, now: float) -> None:
        """Called about once a second while something is open. None: not on a watch page."""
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
        if not self.on_duty:
            return
        self._input = True
        if self.state == CHECKING:
            if not self.hearing:
                if now - self.bar_start > 0.5:
                    self._awake(now, wall)  # no voice can answer, so this does
            else:
                self.awake_at = wall
                self.bar_end = max(self.bar_end, now + INPUT_GRACE)  # awake, but only the voice answers
        elif self.state == UNDO:
            if not self.hearing:
                self._awake(now, wall)
        elif self.state in (WATCHING, BLIND) and not self.after_episode:
            self.state = WATCHING
            self.awake_at = wall
            self._due = False

    def heard(self, intent: intents.Intent, now: float, wall: datetime, info: dict | None = None) -> None:
        """Something you said (not the show). `info`: level and confidence of the answer."""
        kind = intent.kind
        if self.session:
            self._speech += 1
        if kind in (intents.SLEEP_OFF, intents.STOP_TONIGHT):
            if sleep_mode_on(self.settings, wall):
                self.switch(False, wall)
            return
        if kind == intents.SLEEP_ON:
            if not sleep_mode_on(self.settings, wall):
                self.switch(True, wall)
            elif self.state == CHECKING:
                self._awake(now, wall, info)
            return
        if self.state == UNDO:
            # Any sign of life other than agreeing cancels the countdown.
            if kind in (intents.AWAKE, intents.CANCEL):
                self._awake(now, wall, info)
            elif kind in (intents.SNOOZE, intents.AFTER_EPISODE):
                self._command(intent, now, wall, info)
            return
        if kind == intents.SHUTDOWN_NOW and self.on_duty:
            self._mark_now(wall)  # you were awake to say it: resume right here
            self._start_undo("asked", now, keep_mark=True)
            return
        if self.state != CHECKING:
            return  # outside a check, only "shut down" and the switch mean anything
        if kind == intents.AWAKE:
            self._awake(now, wall, info)
        elif kind == intents.ASLEEP:
            self._start_undo("said_no", now, keep_mark=True)
        elif kind in (intents.SNOOZE, intents.AFTER_EPISODE):
            self._command(intent, now, wall, info)
        elif not self.extended:
            self.extended = True
            self.bar_end += 60

    def switch(self, on: bool, wall: datetime) -> None:
        """Sleep mode on or off for tonight; after that, the hours decide again."""
        s = self.settings
        if (on and s.scheduled and in_night(s, wall)) or (not on and not s.scheduled):
            changes = {"tonight": "", "tonight_until": ""}  # just what the hours say anyway
        else:
            until = tonight_ends(s, wall).isoformat(timespec="seconds")
            changes = {"tonight": "on" if on else "off", "tonight_until": until}
        self.save(changes)
        if not on and self.on_duty:
            self.reset_session("switched_off")

    def tick(self, now: float, wall: datetime, mic_ok: bool, hearing: bool | None = None) -> Effect | None:
        self.hearing = mic_ok if hearing is None else hearing
        jumped = self.last_tick is not None and now - self.last_tick > CLOCK_JUMP
        self.last_tick = now
        if jumped and self.on_duty:
            self.reset_session("pc_slept")  # the PC was asleep, so whoever woke it is awake

        if self.state == IDLE:
            if self._may_start(now, wall):
                self._begin(now, wall)
            return None

        if self.state in (CHECKING, UNDO):
            self._advance(now, wall)
            if now >= self.bar_end:
                return self._shutdown(self.undo_reason if self.state == UNDO else "no_answer", now, wall)
            return None

        if not sleep_mode_on(self.settings, wall):
            self.reset_session("hours_over")
            return None

        if self._held_by_user(now):
            if self.held_since is None:
                self.held_since = now
            if (self.left_page or now - self.last_report > LOST_AFTER) and now - self.held_since > 60:
                self.reset_session("stopped")  # they closed it themselves
            return None
        if self.held_since is not None:
            paused = now - self.held_since
            self.minute_start += paused
            self.bar_end += paused
            self.after_deadline += paused
            if self.snooze_until:
                self.snooze_until += paused
            self.held_since = None
            self._input = True  # pressing play again: awake

        self._advance(now, wall)

        if self.state == BLIND:
            if mic_ok:
                self.state = WATCHING  # the microphone came back, so ask properly
                self._due = True
            elif now >= self.bar_end:
                return self._shutdown("no_microphone", now, wall)
            else:
                return None

        if self.after_episode:
            if now >= self.after_deadline:
                self._start_undo("after_episode", now)
            return None

        if self._due and now >= self.snooze_until:
            self._due = False
            self._ask(now, wall, mic_ok)
        return None

    def trial(self, now: float, wall: datetime, seconds: int) -> None:
        """Ask right now, so the user can see and try it. A practice answer teaches nothing."""
        self.reset_session("practice")
        self.state = CHECKING
        self.asked_at = wall
        self.extended = False
        self.bar_start, self.bar_end = now, now + seconds

    # --- internals ---

    def _may_start(self, now: float, wall: datetime) -> bool:
        fresh = now - self.last_report < LOST_AFTER
        return bool(self.playback and self.playback.playing and fresh and sleep_mode_on(self.settings, wall))

    def _begin(self, now: float, wall: datetime) -> None:
        self.reset_session()
        self.state = WATCHING
        self.awake_at = self.started_at = wall
        self.minute_start, self.minute = now, 0
        self.belief = self.brain.belief(wall)
        self.session = SessionLog(
            id=uuid.uuid4().hex, started=wall, nap=self.belief.nap, weekend=self.belief.weekend,
            start_snapshot=copy(self.playback), practice=self.settings.practice,
        )  # fmt: skip
        self._forecast(now, wall)

    def _advance(self, now: float, wall: datetime) -> None:
        """Close every minute that has passed."""
        if not self.session:
            return
        while now - self.minute_start >= 60:
            self.minute_start += 60
            self._close_minute(wall)

    def _close_minute(self, wall: datetime) -> None:
        t = self.minute
        room = self.room()
        row = sleep.Minute(
            t=t, wall=wall, input=self._input, speech=self._speech if self.hearing else None,
            activity=getattr(room, "activity", None), breath=getattr(room, "breath", None),
            answered=self._answered, checking=self.state in (CHECKING, BLIND),
        )  # fmt: skip
        self.belief.step(row)
        if self._input or self._answered:
            self.belief.confirm(t)
            self.sure_minute = t
        self.session.rows.append(row)
        playing = self.playback if self.playback and self.playback.playing else None
        self.session.snapshots.append(copy(playing))
        self._input = self._answered = False
        self._speech = 0
        self.minute = t + 1
        if self.state == WATCHING and not self.after_episode:
            self._due = self.belief.should_ask(t, self.rule(), t - self.sure_minute, t - self.answered_minute)
        self._forecast(self.minute_start, wall)

    def _forecast(self, now: float, wall: datetime) -> None:
        if not self.belief:
            return
        t = self.minute - 1
        ahead = self.belief.minutes_until(t, wall, self.rule(), t - self.sure_minute, t - self.answered_minute)
        self.next_check = max(now + ahead * 60, self.snooze_until)

    def _ask(self, now: float, wall: datetime, mic_ok: bool) -> None:
        self.asked_at = wall
        self.check_minute = self.minute
        self.bar_start, self.bar_end = now, now + self.settings.bar_seconds
        self.extended = False
        if mic_ok or self.settings.no_mic == "check":
            self.state = CHECKING
        elif self.settings.no_mic == "shutdown":
            self.state = BLIND
        else:
            self.snooze_until = now + self.rule().min_gap * 60  # "don't check" without a microphone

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
        # Input right around the stop caused it. Once the video is off screen, any later
        # input also means somebody is up and has moved on to something else.
        around = abs(self.stopped_at - self.last_input) <= USER_ACTION_WINDOW
        if around or ((lost or self.left_page) and self.last_input > self.stopped_at):
            self.stopped_by_user = True
        return self.stopped_by_user

    def _mark_now(self, wall: datetime) -> None:
        """Where to resume: right here (you were awake)."""
        self.asked_at = wall
        self.mark = self._mark_from(self.playback)

    @staticmethod
    def _mark_from(playback: Playback | None) -> dict | None:
        if not playback or not playback.movie_id:
            return None
        return {
            "show_id": playback.show_id or playback.movie_id, "movie_id": playback.movie_id,
            "show": playback.show, "episode": playback.episode, "position": round(playback.position, 1),
        }  # fmt: skip

    def _mark_asleep(self) -> None:
        """Where to resume: about when you fell asleep."""
        onset = self.belief.onset(ONSET_QUANTILE) if self.belief else None
        if onset is None or not self.session:
            self.mark = self._mark_from(self.playback)
            return
        index = int(onset) - 1  # the end of the minute before: the moment that minute began
        shots = self.session.snapshots
        chosen = None
        for i in range(min(index, len(shots) - 1), -1, -1):
            if shots[i]:
                chosen = shots[i]
                break
        chosen = chosen or self.session.start_snapshot or self.playback
        self.mark = self._mark_from(chosen)
        if self.mark and self.started_at:
            self.mark["asleep_at"] = (self.started_at + timedelta(minutes=onset)).isoformat(timespec="seconds")

    def _shutdown(self, reason: str, now: float, wall: datetime) -> Effect:
        if not self.session:
            return Effect("shutdown", reason)  # asked again after Windows said no: already kept
        if reason in ASLEEP_REASONS:
            self._mark_asleep()
        if reason == "after_episode":
            self.mark = None
        outcome = "asleep" if reason in ASLEEP_REASONS else "event"
        finished = self._finish(outcome, reason, now, wall)
        return Effect("shutdown", reason, finished)

    def _finish(self, outcome: str, reason: str, now: float | None, wall: datetime | None = None) -> SessionLog | None:
        session, belief = self.session, self.belief
        self.session = None
        wall = wall or datetime.now()
        if now is not None and now - self.minute_start >= 15 and outcome != "asleep":
            # The minute in progress counts too, so a "good night" lands in the minute it was said.
            session.rows.append(sleep.Minute(t=self.minute, wall=wall, input=self._input, answered=self._answered,
                                             speech=self._speech if self.hearing else None))  # fmt: skip
        session.ended, session.outcome, session.reason = wall, outcome, reason
        session.last_awake = self.sure_minute
        if outcome == "asleep":
            detected = self.check_minute if self.check_minute is not None else self.minute
            session.detected = max(detected, self.sure_minute + 1)  # a touch during the check: asleep after it
            if belief:
                session.onset = tuple(belief.onset(q) for q in (0.1, 0.5, 0.9))
        else:
            session.detected = max(0, len(session.rows) - 1)
        if self.playback:
            session.show, session.episode = self.playback.show, self.playback.episode
        if outcome in ("asleep", "event"):
            self.brain.slept_at = wall
        if session.rows:
            self.finished.append(session)
        return session

    def _awake(self, now: float, wall: datetime, info: dict | None = None) -> None:
        latency = now - self.bar_start if self.state == CHECKING else None
        self.state = WATCHING
        self.checks_answered += 1
        self.awake_at = wall
        self.after_episode = ""
        self.mark = None
        self.held_since = None
        self.snooze_until = 0.0
        self._due = False
        if not self.session:
            return  # a practice check
        self._answered = True
        self.answered_minute = self.minute
        if info and latency is not None and self.belief:
            level, confidence = float(info.get("level", -32.0)), float(info.get("confidence", -0.35))
            self.belief.answered(self.minute, *self.brain.model.answer_z(latency, level, confidence))
            self.session.answers.append((self.minute, wall.isoformat(timespec="seconds"), round(latency, 2), round(level, 1), round(confidence, 3)))
        self.belief.confirm(self.minute - 1)
        self.sure_minute = self.minute - 1
        self._forecast(now, wall)

    def _command(self, intent: intents.Intent, now: float, wall: datetime, info: dict | None = None) -> None:
        self._awake(now, wall, info)
        if intent.kind == intents.SNOOZE:
            self.snooze_until = now + intent.minutes * 60
            self.next_check = max(self.next_check, self.snooze_until)
        elif intent.kind == intents.AFTER_EPISODE and self.playback:
            self.after_episode = self.playback.movie_id
            left = max(0.0, self.playback.duration - self.playback.position)
            # Normally the player moving on ends this. The deadline covers it just stopping.
            self.after_deadline = now + left + 30

    def _start_undo(self, reason: str, now: float, keep_mark: bool = False) -> None:
        if not keep_mark:
            self.mark = None
        elif reason == "said_no" and self.mark is None:
            self.mark = self._mark_from(self.playback)
        self.state = UNDO
        self.undo_reason = reason
        self.bar_start, self.bar_end = now, now + self.settings.undo_seconds
