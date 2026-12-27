import json
import math
import random
from datetime import datetime, timedelta

import numpy as np
import pytest

from drowse import diary as diary_module
from drowse import sleep
from drowse.diary import Diary, SessionLog

EVENING = datetime(2026, 1, 6, 22, 0)  # a Tuesday


def flat(h):
    """The same chance h of falling asleep every minute, with no doubt about it."""
    mu = np.zeros(sleep.D)
    mu[0] = math.log(h / (1 - h))
    return sleep.Model(mu=mu, cov=np.eye(sleep.D) * 1e-9)


def unseen(t):
    return sleep.Minute(t=t, wall=EVENING + timedelta(minutes=t + 1), observed=False)


# --- the belief ---


def test_with_nothing_seen_the_belief_follows_the_hazard_alone():
    belief = sleep.Belief(flat(0.05))
    for t in range(20):
        belief.step(unseen(t))
    assert belief.asleep == pytest.approx(1 - 0.95**20, rel=1e-6)
    weights = [0.05 * 0.95**k for k in range(20)]
    median = next(k for k in range(20) if sum(weights[: k + 1]) >= 0.5 * sum(weights))
    assert belief.onset(0.5) == median + 0.5
    assert belief.onset(0.1) <= belief.onset(0.5) <= belief.onset(0.9)
    # Asleep at least 8 minutes at the end of minute 19: fell asleep by minute 11.
    assert belief.asleep_for(19, 8) == pytest.approx(1 - 0.95**12, rel=1e-6)


def test_using_the_pc_means_awake():
    model = flat(0.05)
    quiet, used = sleep.Belief(model), sleep.Belief(model)
    for t in range(10):
        quiet.step(sleep.Minute(t=t, wall=EVENING, speech=0))
        used.step(sleep.Minute(t=t, wall=EVENING, speech=0, input=t == 9))
    assert used.asleep < 0.2 * quiet.asleep
    used.confirm(9)
    assert (used.asleep, used.since, used.onset(0.5)) == (0.0, 10, None)


def test_room_sounds_move_the_belief_but_never_decide_alone():
    model = sleep.Model()
    still, moving = sleep.Belief(model), sleep.Belief(model)
    for t in range(15):
        still.step(sleep.Minute(t=t, wall=EVENING, activity=0.02, breath=0.45))
        moving.step(sleep.Minute(t=t, wall=EVENING, activity=0.3, breath=0.1))
    assert moving.asleep < still.asleep
    one = sleep.Belief(model)
    one.step(sleep.Minute(t=0, wall=EVENING, activity=0.0001, breath=0.99))
    assert one.asleep < 0.5


def test_when_to_ask():
    rule = sleep.rule("balanced", 120, 45)
    assert (rule.longer_than, rule.chance, rule.min_gap, rule.longest) == (8.0, 0.2, 5, 45)
    assert sleep.rule("fast", 600, 45).longer_than == 1.0  # a very long bar still asks
    belief = sleep.Belief(flat(1e-9))
    assert not belief.should_ask(44, rule, 44, 44)
    assert belief.should_ask(45, rule, 45, 45)  # the longest wait
    sleepy = sleep.Belief(flat(0.5))
    for t in range(4):
        sleepy.step(unseen(t))
    assert sleepy.asleep >= rule.sure and sleepy.should_ask(3, rule, 4, 10)
    assert not sleepy.should_ask(3, rule, 4, 4)  # too soon after an answer
    assert belief.minutes_until(-1, EVENING, rule, 0, 0) == 45


def test_answers_compared_with_your_usual_ones():
    model = sleep.Model()
    slow, quiet, unclear = model.answer_z(15.0, -42.0, -0.9)
    assert slow > 1 and quiet > 1 and unclear > 1
    assert all(z < 0 for z in model.answer_z(2.0, -24.0, -0.1))
    assert model.answer_z(600.0, -90.0, -5.0) == (3.0, 3.0, 3.0)
    belief = sleep.Belief(model)
    belief.answered(10, slow, quiet, unclear)
    assert belief.drowsiness(10) == (slow, quiet, unclear)
    assert belief.drowsiness(40)[0] == pytest.approx(slow * math.exp(-1))


def test_naps_and_weekends():
    brain = sleep.Brain(slept_at=EVENING - timedelta(hours=2))
    assert brain.nap(EVENING) == pytest.approx(math.exp(-2 / 3))
    assert brain.nap(EVENING + timedelta(hours=9)) > 0 and brain.nap(EVENING + timedelta(hours=11)) == 0  # 13 h: last night
    assert sleep.Brain().nap(EVENING) == 0
    assert sleep.weekend(datetime(2026, 1, 9, 23)) == 1  # Friday night
    assert sleep.weekend(datetime(2026, 1, 10, 2)) == 1  # still Friday's night
    assert sleep.weekend(EVENING) == 0


# --- learning ---


def viewer(rng, nights, true_logit, touch=0.25, delay=10, starts=(21, 27)):
    """Sessions as the engine would keep them, from a made-up viewer."""
    records = []
    for i in range(nights):
        start = datetime(2026, 1, 5, 0, 0) + timedelta(days=i, hours=starts[i % len(starts)])
        onset = sleep.simulate_user(rng, start, lambda wall, m: sleep.sigmoid(true_logit(wall, m)), minutes=240)
        total = 240 if onset is None else onset + delay + 2
        rows = [sleep.Minute(t=t, wall=start + timedelta(minutes=t + 1), speech=0,
                             input=(onset is None or t < onset) and rng.random() < touch) for t in range(total)]  # fmt: skip
        touched = [r.t for r in rows if r.input]
        last_awake = touched[-1] if touched else -1
        if onset is None:
            records.append(sleep.record(rows, "censored", last_awake, total - 1, 0.0, sleep.weekend(start)))
        else:
            records.append(sleep.record(rows, "asleep", last_awake, onset + delay, 0.0, sleep.weekend(start)))
    return records


def at(model, hour):
    wall = datetime(2026, 2, 3, 0, 0) + timedelta(hours=hour)
    return model.hazard(sleep.covariates(wall, 60, 0.0, 0.0))


def test_learns_when_you_fall_asleep():
    # This viewer is sleepiest early in the evening, unlike most people (and the starting guess).
    def early_sleeper(wall, minute):
        hours = (wall.hour + wall.minute / 60 - 21) % 24
        return -2.6 - 1.4 * min(hours, 24 - hours) / 6

    prior = sleep.Model()
    assert at(prior, 21) < at(prior, 27)
    learned = sleep.fit(viewer(random.Random(5), 80, early_sleeper))
    assert at(learned, 21) > 1.5 * at(learned, 27)
    assert learned.sessions == 80 and learned.nights > 40 and learned.fitted
    assert 13 <= 60 * learned.input_rate <= 17  # touches an hour while awake: 15
    facts = learned.explain()
    assert facts["learned"] and facts["changed"] and facts["touches_per_hour"] == round(60 * learned.input_rate, 1)


def test_fitting_without_sessions_keeps_the_starting_guess():
    model = sleep.fit([])
    mu, cov = sleep.prior()
    assert np.allclose(model.mu, mu) and np.allclose(model.cov, cov) and model.sessions == 0
    assert not model.explain()["learned"]


def test_a_missed_check_says_you_fell_asleep_between_the_last_sign_and_the_check():
    rows = [sleep.Minute(t=t, wall=EVENING + timedelta(minutes=t + 1), speech=0, input=t == 10) for t in range(33)]
    model = flat(0.02)
    fell, stayed, awake, asleep = sleep._weights(sleep.record(rows, "asleep", 10, 30, 0.0, 0.0), model, model.mu)
    assert fell[:11].sum() == 0 and fell[31:].sum() == 0
    assert fell[11:31].sum() == pytest.approx(1.0)
    assert (stayed[:11] == 1).all() and (asleep[31:] == 1).all()
    fell, stayed, _, _ = sleep._weights(sleep.record(rows, "event", 10, 20, 0.0, 0.0), model, model.mu)
    assert fell[20] == 1 and fell.sum() == 1 and stayed[:20].sum() == 20
    fell, stayed, _, _ = sleep._weights(sleep.record(rows, "censored", 10, 32, 0.0, 0.0), model, model.mu)
    assert fell.sum() == 0 and (stayed == 1).all()


def test_the_model_survives_a_restart():
    model = sleep.fit(viewer(random.Random(2), 12, lambda wall, m: -3.0))
    again = sleep.Model.from_json(json.loads(json.dumps(model.to_json())))
    assert np.allclose(again.mu, model.mu) and np.allclose(again.cov, model.cov)
    assert (again.room, again.answers, again.sessions) == (model.room, model.answers, model.sessions)
    wrong = model.to_json() | {"mu": [0.0, 1.0]}
    with pytest.raises(ValueError):
        sleep.Model.from_json(wrong)


def test_the_curve_to_show():
    points = sleep.Model().curve(samples=100)
    assert len(points) == 49 and points[0]["clock"] == "18:00" and points[-1]["clock"] == "06:00"
    for p in points:
        assert 0 <= p["low"] <= p["chance"] <= p["high"] <= 1
    late = max(points, key=lambda p: p["chance"])["clock"]
    assert "02:00" <= late <= "04:00"  # most people are sleepiest in the small hours


# --- the diary ---


def session(sid, started, outcome="asleep", reason="no_answer", minutes=20, answers=()):
    rows = [sleep.Minute(t=t, wall=started + timedelta(minutes=t + 1), input=t == 5, speech=0, activity=0.1, breath=0.2)
            for t in range(minutes)]  # fmt: skip
    return SessionLog(
        id=sid, started=started, nap=0.0, weekend=0.0, rows=rows, answers=list(answers),
        ended=started + timedelta(minutes=minutes), outcome=outcome, reason=reason, last_awake=5,
        detected=minutes - 3, onset=(7.5, 9.5, 14.5),
    )  # fmt: skip


def test_the_diary_keeps_sessions_to_learn_from(tmp_path):
    book = Diary(tmp_path / "sleep.db")
    book.save(session("a", EVENING, answers=[(4, "2026-01-06T22:05:00", 3.2, -30.0, -0.3)]))
    book.save(session("b", EVENING + timedelta(days=1), outcome="censored", reason="stopped"))
    records = book.records()
    assert [r.outcome for r in records] == ["asleep", "censored"]  # oldest first
    first = records[0]
    assert (first.last_awake, first.detected, first.X.shape) == (5, 17, (20, sleep.D))
    assert first.inputs[5] == 1 and first.inputs.sum() == 1 and first.activity[0] == pytest.approx(0.1)
    assert book.answers() == [(3.2, -30.0, -0.3)]
    assert book.last_sleep() == EVENING + timedelta(minutes=20)
    assert Diary(tmp_path / "sleep.db").count() == 2


def test_the_diary_forgets_the_oldest(tmp_path, monkeypatch):
    monkeypatch.setattr(diary_module, "KEEP", 3)
    book = Diary(tmp_path / "sleep.db")
    for day in range(5):
        book.save(session(f"s{day}", EVENING + timedelta(days=day)))
    assert book.count() == 3
    assert [r.started[:10] for r in book.records()] == ["2026-01-08", "2026-01-09", "2026-01-10"]


def test_nights_from_nodoff_are_read_once(tmp_path):
    history = [
        {"started": "2026-01-01T22:00:00", "awake": "2026-01-01T22:30:00", "asked": "2026-01-01T22:50:00",
         "shutdown": "2026-01-01T22:52:00", "reason": "no_answer"},
        {"started": "2026-01-02T22:00:00", "shutdown": "2026-01-02T23:10:00", "reason": "said_no"},
        {"started": "2026-01-03T22:00:00", "asked": "2026-01-03T22:01:00", "shutdown": "2026-01-03T22:02:00",
         "reason": "no_answer"},  # a test with a one-minute check
        {"started": "2026-01-04T22:00:00", "shutdown": "2026-01-04T23:00:00", "reason": "stopped"},
        {"started": "broken"},
    ]  # fmt: skip
    book = Diary(tmp_path / "sleep.db")
    assert book.import_legacy(history) == 2
    assert book.import_legacy(history) == 0
    asleep, event = book.records()
    assert (asleep.outcome, asleep.last_awake, asleep.detected, asleep.weight) == ("asleep", 30, 50, sleep.LEGACY)
    assert np.isnan(asleep.inputs).all() and (event.outcome, event.detected) == ("event", 70)
    model = sleep.fit(book.records())
    assert model.sessions == 2 and model.nights == 1


def test_clearing_the_diary_also_stops_old_nights_coming_back(tmp_path):
    book = Diary(tmp_path / "sleep.db")
    book.save(session("a", EVENING))
    book.clear()
    assert book.count() == 0 and book.records() == [] and book.last_sleep() is None
    night = {"started": "2026-01-02T22:00:00", "shutdown": "2026-01-02T23:10:00", "reason": "said_no"}
    assert book.import_legacy([night]) == 0
