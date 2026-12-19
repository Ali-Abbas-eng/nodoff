from datetime import datetime, timedelta

from nodoff.learn import estimate, nights


def night(day, asleep_between, reason="no_answer"):
    start = datetime(2026, 12, day, 23, 0)
    low, high = asleep_between
    at = lambda m: (start + timedelta(minutes=m)).isoformat()  # noqa: E731
    return {"started": at(0), "awake": at(low), "asked": at(high), "shutdown": at(high + 2), "reason": reason}


def test_needs_three_nights():
    result = estimate([night(1, (20, 40)), night(2, (30, 50))])
    assert result["minutes"] is None and result["nights"] == 2


def test_middle_of_recent_nights_rounded_to_five():
    history = [night(d, (30, 50)) for d in range(1, 6)]  # always asleep around 40
    assert estimate(history)["minutes"] == 40


def test_recent_nights_count_more():
    old = [night(d, (80, 100)) for d in range(1, 6)]
    new = [night(d, (20, 40)) for d in range(6, 12)]
    assert estimate(old + new)["minutes"] == 30


def test_only_nights_you_fell_asleep_count():
    history = [night(1, (20, 40), "said_no"), night(2, (20, 40), "asked"), {"reason": "no_answer"}]
    assert nights(history) == []


def test_kept_within_sensible_bounds():
    assert estimate([night(d, (1, 3)) for d in range(1, 5)])["minutes"] == 10
    assert estimate([night(d, (300, 400)) for d in range(1, 5)])["minutes"] == 120
