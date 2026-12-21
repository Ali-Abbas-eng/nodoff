from datetime import datetime, timedelta

from nodoff import intents
from nodoff.config import Settings
from nodoff.engine import BLIND, CHECKING, IDLE, UNDO, WATCHING, Engine, Playback
from nodoff.intents import Intent

YES = Intent(intents.AWAKE)


class Night:
    """Runs the engine one simulated second at a time."""

    def __init__(self, start="22:00", **settings):
        self.engine = Engine(Settings(**settings))
        hour, minute = map(int, start.split(":"))
        self.wall = datetime(2026, 1, 10, hour, minute)
        self.now = 1000.0
        self.mic = True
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
            self.effect = self.engine.tick(self.now, self.wall, self.mic)
            if self.effect:
                break
        return self

    def touch(self):
        self.engine.user_input(self.now, self.wall)

    def say(self, intent):
        self.engine.heard(intent, self.now, self.wall)

    @property
    def state(self):
        return self.engine.state


def test_no_answer_shuts_down_and_marks_where_it_asked():
    n = Night().run(30)
    assert n.state == WATCHING
    n.run(seconds=5)
    assert n.state == CHECKING and n.effect is None
    n.run(1.9)
    assert n.effect is None
    n.run(0.2)
    assert n.effect.reason == "no_answer"
    assert 1895 <= n.engine.mark["position"] <= 1905  # not two minutes later
    assert n.engine.mark["show_id"] == "s1"


def test_yes_waits_twenty_minutes_then_asks_again():
    n = Night().run(30.5)
    n.say(YES)
    assert n.state == WATCHING and n.engine.mark is None
    n.run(19.9)
    assert n.state == WATCHING
    n.run(0.2)
    assert n.state == CHECKING


def test_input_answers_and_restarts_the_wait():
    n = Night().run(30.5)
    n.touch()
    assert n.state == WATCHING
    n.run(15)
    n.touch()
    n.run(19.5)
    assert n.state == WATCHING
    n.run(1)
    assert n.state == CHECKING


def test_unclear_speech_buys_one_minute_only_once():
    n = Night().run(30.1)
    n.say(Intent(intents.UNCLEAR))
    n.say(Intent(intents.UNCLEAR))
    n.run(2.8)
    assert n.effect is None
    n.run(0.3)
    assert n.effect


def test_saying_no_gives_ten_seconds_to_take_it_back():
    n = Night().run(30.1)
    n.say(Intent(intents.ASLEEP))
    assert n.state == UNDO
    n.run(seconds=8)
    n.say(Intent(intents.CANCEL))
    assert n.state == WATCHING
    n.run(20.1)
    n.say(Intent(intents.ASLEEP))
    n.run(seconds=11)
    assert n.effect.reason == "said_no" and n.engine.mark


def test_snooze():
    n = Night().run(30.1)
    n.say(Intent(intents.SNOOZE, 45))
    n.run(44.9)
    assert n.state == WATCHING
    n.run(0.2)
    assert n.state == CHECKING


def test_after_episode_when_netflix_moves_on():
    n = Night().run(30.1)
    n.say(Intent(intents.AFTER_EPISODE))
    n.run(10)
    assert n.state == WATCHING
    n.page = Playback(True, "e2", "s1", "Show", "S1:E2", 0, 3000)
    n.run(seconds=12)
    assert n.effect.reason == "after_episode"


def test_after_episode_when_netflix_just_stops():
    n = Night().run(30.1)
    n.say(Intent(intents.AFTER_EPISODE))
    n.run(18)
    n.page.playing = False
    n.run(3)
    assert n.effect.reason == "after_episode"


def test_stop_asking_tonight_but_back_the_next_night():
    n = Night().run(30.1)
    n.say(Intent(intents.STOP_TONIGHT))
    n.run(60 * 8)
    assert n.state == IDLE
    n.run(60 * 15.1)  # 21:36 the next evening
    assert n.state in (WATCHING, CHECKING)


def test_only_at_night():
    n = Night(start="14:00").run(60 * 6.9)
    assert n.state == IDLE
    n.run(60 * 0.2)
    assert n.state == WATCHING
    late = Night(start="05:40").run(25)
    assert late.state == IDLE and late.effect is None


def test_pausing_stops_the_clock():
    n = Night().run(20)
    n.touch()
    n.page.playing = False
    n.run(120)
    assert n.effect is None and n.state == WATCHING
    n.page.playing = True
    n.run(29)
    assert n.state == WATCHING
    n.run(1.5)
    assert n.state == CHECKING


def test_netflix_stopping_by_itself_does_not_keep_the_pc_on():
    n = Night().run(20)
    n.page.playing = False  # no input: Netflix's own "are you still watching?"
    n.run(13)
    assert n.effect.reason == "no_answer"


def test_browser_crash_does_not_keep_the_pc_on():
    n = Night().run(20)
    n.reporting = False
    n.run(13)
    assert n.effect.reason == "no_answer"


def test_closing_netflix_ends_the_session():
    n = Night().run(20)
    n.touch()
    n.reporting = False
    n.run(5)
    assert n.state == IDLE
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
    n.run(31)
    assert n.state == BLIND and not n.engine.asking
    n.run(2)
    assert n.effect.reason == "no_microphone" and n.engine.mark


def test_no_microphone_but_input_still_counts():
    n = Night()
    n.mic = False
    n.run(31)
    n.touch()
    n.run(5)
    assert n.state == WATCHING and n.effect is None


def test_microphone_returning_brings_back_the_question():
    n = Night()
    n.mic = False
    n.run(31)
    n.mic = True
    n.run(seconds=3)
    assert n.state == CHECKING and n.engine.progress(n.now) < 0.1


def test_shut_down_on_request_any_time():
    n = Night().run(5)
    n.say(YES)
    assert n.state == WATCHING and n.engine.next_check > n.now + 24 * 60
    n.say(Intent(intents.SHUTDOWN_NOW))
    n.run(seconds=11)
    assert n.effect.reason == "asked" and n.engine.mark


def test_waking_the_pc_from_sleep_does_not_shut_it_down():
    n = Night().run(31)
    assert n.state == CHECKING
    n.now += 3600
    n.run(seconds=2)
    assert n.effect is None and n.state in (IDLE, WATCHING)


def test_first_check_can_come_from_learning():
    n = Night()
    n.engine.first_minutes = lambda: 45
    n.run(44.9)
    assert n.state == WATCHING
    n.run(0.2)
    assert n.state == CHECKING and n.engine.started_at is not None


def test_skip_tonight_from_the_menu():
    n = Night().run(10)
    n.engine.skip_tonight(n.wall)
    n.run(60)
    assert n.state == IDLE
    n.engine.resume_tonight()
    n.run(seconds=2)
    assert n.state == WATCHING


def test_switched_off_never_starts():
    n = Night()
    n.engine.settings.enabled = False
    n.run(120)
    assert n.state == IDLE
    n.engine.settings.enabled = True
    n.run(seconds=2)
    assert n.state == WATCHING
