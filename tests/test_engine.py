from datetime import datetime, timedelta

import numpy as np

from drowse import intents, sleep
from drowse.config import Settings
from drowse.engine import (
    BLIND, CHECKING, IDLE, UNDO, WATCHING, Engine, Playback, next_start, sleep_mode_on, tonight_ends,
)  # fmt: skip
from drowse.intents import Intent

YES = Intent(intents.AWAKE)
CLEAR = {"level": -28.0, "confidence": -0.2}


def brain(bias=-20.0):
    """A model with the same chance of falling asleep every minute, and no doubt about it.

    The default, -20, means "never": checks then come only at the longest wait, 45 minutes.
    """
    mu = np.zeros(sleep.D)
    mu[0] = bias
    return sleep.Brain(sleep.Model(mu=mu, cov=np.eye(sleep.D) * 1e-6))


class Night:
    """Runs the engine one simulated second at a time, from a Tuesday evening."""

    def __init__(self, start="22:00", model=None, **settings):
        self.settings = Settings(**settings)
        self.engine = Engine(self.settings, model or brain())
        hour, minute = map(int, start.split(":"))
        self.wall = datetime(2026, 1, 6, hour, minute)
        self.now = 1000.0
        self.mic = True
        self.hearing = None  # as the microphone, unless set
        self.reporting = True
        self.page = Playback(True, "e1", "s1", "Show", "S1:E1", 100.0, 3000.0)
        self.effect = None

    def run(self, minutes=0.0, seconds=0.0):
        for _ in range(round(minutes * 60 + seconds)):
            self.now += 1
            self.wall += timedelta(seconds=1)
            if self.page and self.page.playing:
                self.page.position += 1
            if self.reporting:
                self.engine.report(Playback(**vars(self.page)) if self.page else None, self.now)
            self.effect = self.engine.tick(self.now, self.wall, self.mic, self.hearing)
            if self.effect:
                break
        return self

    def until_asked(self, limit=180):
        for _ in range(limit * 60):
            if self.state == CHECKING:
                return self
            self.run(seconds=1)
        raise AssertionError("never asked")

    def touch(self):
        self.engine.user_input(self.now, self.wall)

    def say(self, intent, info=None):
        self.engine.heard(intent, self.now, self.wall, info)

    @property
    def state(self):
        return self.engine.state


# --- when it asks ---


def test_with_no_sign_of_sleep_it_asks_at_the_longest_wait():
    n = Night().run(seconds=2)
    assert abs(n.engine.next_check - (n.now + 45 * 60)) <= 61  # what the window shows
    n.run(44.8)
    assert n.state == WATCHING
    n.run(0.2)
    assert n.state == CHECKING


def test_the_mouse_and_keyboard_push_the_check_later():
    n = Night().run(30)
    n.touch()
    n.run(44.9)
    assert n.state == WATCHING
    n.run(0.2)
    assert n.state == CHECKING


def test_a_sleepier_model_asks_sooner_and_fast_sooner_than_gentle():
    def first(catch, bias):
        n = Night(model=brain(bias), catch=catch)
        for minute in range(1, 60):
            n.run(1)
            if n.state == CHECKING:
                return minute
        return 60

    sleepy = [first(catch, -2.5) for catch in ("fast", "balanced", "gentle")]
    assert sleepy[0] < sleepy[1] < sleepy[2] < 45
    assert first("balanced", -20) == 46


def test_a_drowsy_answer_brings_the_next_check_sooner():
    def gap(latency, info):
        n = Night(model=sleep.Brain()).until_asked()
        n.run(seconds=latency)
        n.say(YES, info)
        start = n.now
        n.until_asked()
        return n.now - start, n.engine.session.answers[-1]

    drowsy, said = gap(14, {"level": -42.0, "confidence": -0.9})
    crisp, _ = gap(2, CLEAR)
    assert drowsy < crisp
    assert said[2:] == (14.0, -42.0, -0.9)  # latency, loudness, clarity: numbers only


def test_snooze_waits_at_least_that_long():
    n = Night().run(45.1)
    n.say(Intent(intents.SNOOZE, 60), CLEAR)
    n.run(59.8)
    assert n.state == WATCHING
    n.run(0.4)
    assert n.state == CHECKING


# --- answering ---


def test_no_answer_shuts_down():
    n = Night().run(45.1)
    assert n.state == CHECKING and n.engine.asking and n.effect is None
    n.run(1.8)
    assert n.effect is None
    n.run(0.2)
    assert n.effect.reason == "no_answer"
    session = n.effect.session
    assert (session.outcome, session.reason, session.detected) == ("asleep", "no_answer", 45)
    assert session is n.engine.finished[-1] and len(session.rows) == 47


def test_only_your_voice_answers_but_using_the_pc_keeps_the_check_open():
    n = Night().run(45.1)
    n.run(1.7)
    n.touch()
    assert n.state == CHECKING and n.engine.waiting_for_voice(n.now)
    n.run(seconds=25)  # past the end of the bar
    assert n.effect is None and n.state == CHECKING
    n.say(YES, CLEAR)
    assert n.state == WATCHING and n.engine.mark is None


def test_a_touch_alone_does_not_answer():
    n = Night().run(45.1)
    n.touch()
    n.run(2.1)
    assert n.effect.reason == "no_answer"


def test_when_voice_cannot_work_the_mouse_answers():
    n = Night()
    n.hearing = False  # the microphone works, the speech model does not
    n.run(45.1)
    assert n.state == CHECKING
    n.touch()
    assert n.state == WATCHING


def test_unclear_speech_buys_one_more_minute_once():
    n = Night().run(45.1)
    n.say(Intent(intents.UNCLEAR))
    n.say(Intent(intents.UNCLEAR))
    n.run(2.8)
    assert n.effect is None
    n.run(0.3)
    assert n.effect.reason == "no_answer"


def test_saying_no_gives_time_to_take_it_back_by_voice():
    n = Night().run(45.1)
    n.say(Intent(intents.ASLEEP))
    assert n.state == UNDO
    n.run(seconds=5)
    n.touch()
    assert n.state == UNDO  # say "stop" to cancel
    n.say(Intent(intents.CANCEL))
    assert n.state == WATCHING
    n.until_asked()
    n.say(Intent(intents.ASLEEP))
    n.run(seconds=11)
    assert n.effect.reason == "said_no" and n.engine.mark
    assert n.effect.session.outcome == "event"


def test_shut_down_on_request_any_time():
    n = Night().run(5)
    n.say(YES)  # outside a check this means nothing
    assert n.state == WATCHING
    n.say(Intent(intents.SHUTDOWN_NOW))
    assert n.state == UNDO
    n.run(seconds=11)
    assert n.effect.reason == "asked" and abs(n.engine.mark["position"] - 400) <= 1


def test_after_episode_when_netflix_moves_on():
    n = Night().run(45.1)
    n.say(Intent(intents.AFTER_EPISODE), CLEAR)
    n.run(2)
    assert n.state == WATCHING
    n.page = Playback(True, "e2", "s1", "Show", "S1:E2", 0, 3000)
    n.run(seconds=12)
    assert n.effect.reason == "after_episode" and n.engine.mark is None


def test_after_episode_when_netflix_just_stops():
    n = Night().run(45.1)
    n.say(Intent(intents.AFTER_EPISODE), CLEAR)
    n.run(2)
    n.page.playing = False
    n.run(3)
    assert n.effect.reason == "after_episode"


def test_a_practice_check_teaches_nothing():
    n = Night().run(10)
    n.engine.trial(n.now, n.wall, 20)
    assert n.state == CHECKING and n.engine.session is None
    assert n.engine.finished[-1].reason == "practice"
    n.run(seconds=21)
    assert n.effect.reason == "no_answer" and n.effect.session is None


# --- where to resume ---


def test_resumes_from_about_when_you_fell_asleep():
    n = Night(model=brain(-2.5))
    for _ in range(30):
        n.run(seconds=30)
        n.touch()
        n.run(seconds=30)
    touched = n.page.position
    asked = n.until_asked().page.position
    assert asked - touched >= 4 * 60
    n.run(2.1)
    assert n.effect.reason == "no_answer"
    mark = n.engine.mark
    assert touched <= mark["position"] < asked - 60  # not where it asked
    assert mark["show_id"] == "s1" and mark["asleep_at"].startswith("2026-01-06T22:")
    low, middle, high = n.effect.session.onset
    assert 30 <= low <= middle <= high <= 45


# --- when it runs ---


def test_only_during_the_hours():
    n = Night(start="14:00").run(60 * 6.9)
    assert n.state == IDLE
    n.run(60 * 0.2)
    assert n.state == WATCHING
    late = Night(start="05:40").run(25)
    assert late.state == IDLE and late.effect is None
    assert late.engine.finished[-1].reason == "hours_over"


def test_tonight_ends_with_the_night_that_is_on_or_the_coming_one():
    hours = Settings(night_start="21:00", night_end="06:00")
    assert tonight_ends(hours, datetime(2026, 1, 6, 23, 0)) == datetime(2026, 1, 7, 6, 0)
    assert tonight_ends(hours, datetime(2026, 1, 7, 2, 0)) == datetime(2026, 1, 7, 6, 0)
    assert tonight_ends(hours, datetime(2026, 1, 7, 14, 0)) == datetime(2026, 1, 8, 6, 0)
    assert next_start(hours, datetime(2026, 1, 7, 2, 0)) == datetime(2026, 1, 7, 21, 0)
    nap = Settings(night_start="13:00", night_end="15:00")
    assert tonight_ends(nap, datetime(2026, 1, 7, 9, 0)) == datetime(2026, 1, 7, 15, 0)


def test_a_switch_for_tonight_runs_out():
    off = Settings(tonight="off", tonight_until="2026-01-07T06:00:00")
    assert not sleep_mode_on(off, datetime(2026, 1, 6, 23, 0))
    assert sleep_mode_on(off, datetime(2026, 1, 7, 23, 0))
    on = Settings(scheduled=False, tonight="on", tonight_until="2026-01-07T06:00:00")
    assert sleep_mode_on(on, datetime(2026, 1, 6, 15, 0))
    assert not sleep_mode_on(on, datetime(2026, 1, 7, 23, 0))


def test_sleep_mode_off_for_tonight_by_voice():
    n = Night().run(10)
    n.say(Intent(intents.SLEEP_OFF))
    assert n.state == IDLE
    assert (n.settings.tonight, n.settings.tonight_until) == ("off", "2026-01-07T06:00:00")
    ended = n.engine.finished[-1]
    assert (ended.outcome, ended.reason) == ("censored", "switched_off")
    n.run(60 * 8)  # 06:10
    assert n.state == IDLE
    n.run(60 * 15)  # 21:10 the next evening
    assert n.state == WATCHING


def test_stop_asking_tonight_is_sleep_mode_off():
    n = Night().run(45.1)
    n.say(Intent(intents.STOP_TONIGHT))
    assert n.state == IDLE and n.settings.tonight == "off"


def test_sleep_mode_on_outside_the_hours():
    n = Night(start="15:00").run(5)
    assert n.state == IDLE
    n.say(Intent(intents.SLEEP_ON))
    assert (n.settings.tonight, n.settings.tonight_until) == ("on", "2026-01-07T06:00:00")
    n.run(seconds=2)
    assert n.state == WATCHING


def test_switching_back_to_what_the_hours_say_clears_the_switch():
    n = Night().run(5)
    n.engine.switch(False, n.wall)
    assert n.state == IDLE and n.settings.tonight == "off"
    n.engine.switch(True, n.wall)
    assert (n.settings.tonight, n.settings.tonight_until) == ("", "")
    n.run(seconds=2)
    assert n.state == WATCHING


def test_without_set_hours_only_on_nights_it_is_switched_on():
    n = Night(scheduled=False).run(60)
    assert n.state == IDLE
    n.say(Intent(intents.SLEEP_ON))
    n.run(seconds=2)
    assert n.state == WATCHING and n.settings.tonight_until == "2026-01-07T06:00:00"
    n.engine.switch(False, n.wall)
    assert n.state == IDLE and (n.settings.tonight, n.settings.tonight_until) == ("", "")


def test_saying_sleep_mode_on_during_a_check_answers_it():
    n = Night().run(45.1)
    n.say(Intent(intents.SLEEP_ON))
    assert n.state == WATCHING


# --- the browser and the PC ---


def test_pausing_stops_the_clock():
    n = Night().run(20)
    n.touch()
    n.page.playing = False
    n.run(120)
    assert n.effect is None and n.state == WATCHING
    n.page.playing = True
    n.run(44.9)
    assert n.state == WATCHING
    n.run(0.2)
    assert n.state == CHECKING


def test_netflix_stopping_by_itself_does_not_keep_the_pc_on():
    n = Night().run(20)
    n.page.playing = False  # no input: Netflix's own "are you still watching?"
    n.run(27.1)
    assert n.effect.reason == "no_answer"


def test_browser_crash_does_not_keep_the_pc_on():
    n = Night().run(20)
    n.reporting = False
    n.run(27.1)
    assert n.effect.reason == "no_answer"


def test_closing_netflix_ends_the_session():
    n = Night().run(20)
    n.touch()
    n.reporting = False
    n.run(5)
    assert n.state == IDLE and n.engine.finished[-1].reason == "stopped"
    n.run(120)
    assert n.effect is None


def test_moving_on_after_the_series_ends():
    n = Night().run(20)
    n.page = None  # back to the browse page by itself
    n.run(5)
    assert n.state == WATCHING
    n.touch()
    n.run(2)
    assert n.state == IDLE


def test_no_microphone_shuts_down_without_a_message():
    n = Night()
    n.mic = False
    n.run(45.1)
    assert n.state == BLIND and not n.engine.asking
    n.run(2)
    assert n.effect.reason == "no_microphone" and n.engine.mark


def test_no_microphone_but_input_still_counts():
    n = Night()
    n.mic = False
    n.run(45.1)
    n.touch()
    n.run(5)
    assert n.state == WATCHING and n.effect is None


def test_microphone_returning_brings_back_the_question():
    n = Night()
    n.mic = False
    n.run(45.1)
    n.mic = True
    n.run(seconds=3)
    assert n.state == CHECKING and n.engine.progress(n.now) < 0.1


def test_waking_the_pc_from_sleep_does_not_shut_it_down():
    n = Night().run(45.1)
    assert n.state == CHECKING
    n.now += 3600
    n.wall += timedelta(hours=1)
    n.run(seconds=2)
    assert n.effect is None and n.state in (IDLE, WATCHING)
    assert n.engine.finished[-1].reason == "pc_slept"
