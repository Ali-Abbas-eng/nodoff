import pytest

from drowse.intents import is_echo, parse


@pytest.mark.parametrize(
    "text, kind",
    [
        ("Yes.", "awake"), ("Yeah, I'm still here", "awake"), ("I'm awake!", "awake"), ("Yep", "awake"),
        ("No, I'm still watching.", "awake"), ("I'm not sleeping", "awake"), ("I didn't fall asleep", "awake"),
        ("Of course", "awake"), ("Mm-hmm.", "awake"), ("Don't shut down", "awake"), ("Don’t turn it off!", "awake"),
        ("No.", "asleep"), ("Good night", "asleep"), ("I'm going to sleep", "asleep"), ("I'm not watching", "asleep"),
        ("Stop asking tonight", "stop_tonight"), ("don't ask me again tonight", "stop_tonight"),
        ("After this episode", "after_episode"), ("shut down after this episode", "after_episode"),
        ("Shut down now", "shutdown_now"), ("turn off the computer", "shutdown_now"), ("Shutdown", "shutdown_now"),
        ("Stop", "cancel"), ("No, wait", "cancel"), ("cancel that", "cancel"),
        ("purple elephants", "unclear"),
        ("Sleep mode off", "sleep_off"), ("switch off sleep mode", "sleep_off"), ("turn sleep mode off", "sleep_off"),
        ("No limits tonight", "sleep_off"), ("Sleep mode on.", "sleep_on"), ("Start sleep mode", "sleep_on"),
        ("turn on sleep mode please", "sleep_on"), ("switch off the computer", "shutdown_now"),
    ],
)  # fmt: skip
def test_meaning(text, kind):
    assert parse(text).kind == kind


@pytest.mark.parametrize(
    "text, minutes",
    [
        ("Give me 30 more minutes", 30), ("give me thirty more minutes", 30), ("forty-five minutes please", 45),
        ("another hour", 60), ("half an hour", 30), ("two hours", 120), ("an hour and a half", 90),
        ("9000 minutes", 240),
    ],
)  # fmt: skip
def test_snooze(text, minutes):
    assert (parse(text).kind, parse(text).minutes) == ("snooze", minutes)


@pytest.mark.parametrize("text", ["", "...", "Thank you.", "Thanks for watching!"])
def test_nothing_said(text):
    assert parse(text) is None


def test_echo():
    assert is_echo("Yes.", "Are you sure? Yes. Then go.")
    assert is_echo("we have to leave the city", "we have to leave this city tonight")
    assert not is_echo("yes", "where were you last night")
    assert not is_echo("yes I'm awake", "where were you last night")
    assert not is_echo("yes", "")
