"""How likely you are to be asleep, learned from your own nights.

Every minute you watch, there is a small chance you fall asleep in it: the hazard. It depends on
the time of day, how long you have been watching, whether you slept earlier that evening (a nap),
the weekend, and how drowsy your last answer sounded: slow, quiet or mumbled. The weights come
from your past sessions, by Bayesian logistic regression; a Laplace approximation (a Gaussian
around the best weights) says how sure Drowse is of them, and while it is unsure it asks sooner.

A night that ends with a missed check only says you fell asleep somewhere between the last sure
sign of life and that check: such nights count as an interval, not a moment (interval censoring).
Nights you stopped watching yourself say only that you stayed awake that long. A nap is a session
of its own; the next one knows how long ago you woke from it.

While you watch, Drowse keeps a belief about whether and since when you have been asleep, from the
last moment you were surely awake (you answered, or used the mouse or keyboard). What it hears in
the room nudges the belief: movement and talking point to awake, quiet with a slow regular rhythm
(breathing, snoring) to asleep. How much each sound counts is learned too.

It asks when there is a fair chance you have been asleep for longer than you chose (see CATCH).
"""

import math
import random
from copy import deepcopy
from dataclasses import dataclass, field
from datetime import datetime, timedelta

import numpy as np

FEATURES = ("bias", "day_sin", "day_cos", "half_sin", "half_cos", "watching", "nap", "weekend", "slow", "quiet", "unclear")
D = len(FEATURES)
WATCH_SCALE = math.log(121)  # "watching" reaches 1 after two hours
ANSWER_FADE = 30.0  # minutes after which a drowsy answer counts for a third
NAP_FADE = 3.0  # hours
NAP_WINDOW = 12.0  # hours: an earlier sleep than this is last night, not a nap
PEAK = 3 / 24  # by default, sleepiest around 03:00

# How quickly to catch sleep. Drowse asks when the chance that you have been asleep for longer than
# `delay` minutes, less the time the bar takes, reaches `chance`; or as soon as it is `sure` you are
# asleep. `min_gap` minutes at least between checks you answered.
CATCH = {
    "fast": {"delay": 5, "chance": 0.2, "sure": 0.6, "min_gap": 3},
    "balanced": {"delay": 10, "chance": 0.2, "sure": 0.75, "min_gap": 5},
    "gentle": {"delay": 20, "chance": 0.3, "sure": 0.9, "min_gap": 10},
}

TEMPER = 0.5  # room sounds in one minute are only partly independent of the next
ROOM_CAP = 2.0  # and never decide a minute alone
INPUT_WHILE_ASLEEP = 1e-3
ROOM_PRIOR = {
    "awake": {"activity": (-2.6, 1.2), "breath": (0.22, 0.12)},
    "asleep": {"activity": (-3.8, 1.2), "breath": (0.38, 0.14)},
}
ANSWER_PRIOR = {"latency": (math.log(5.0), 0.6), "level": (-32.0, 6.0), "confidence": (-0.35, 0.3)}
PRIOR_SD = (0.6, 0.6, 0.6, 0.3, 0.3, 0.5, 0.7, 0.4, 0.3, 0.3, 0.3)
FADE = 0.98  # each older session counts this much less
LEGACY = 0.5  # nights from Nodoff, with less known about them


def sigmoid(z):
    return 1.0 / (1.0 + np.exp(-z))


def _logit(p):
    p = np.clip(p, 0.002, 0.998)
    return np.log(p / (1 - p))


def nap_value(hours: float | None) -> float:
    """How fresh an earlier sleep is: 1 just after waking, fading over a few hours."""
    if hours is None or hours < 0 or hours > NAP_WINDOW:
        return 0.0
    return math.exp(-hours / NAP_FADE)


def weekend(wall: datetime) -> float:
    """1 on Friday and Saturday nights (until noon the next day)."""
    night = wall - timedelta(days=1) if wall.hour < 12 else wall
    return 1.0 if night.weekday() in (4, 5) else 0.0


def covariates(wall: datetime, minute: int, nap: float, weekend_: float, slow=0.0, quiet=0.0, unclear=0.0) -> np.ndarray:
    a = 2 * math.pi * (wall.hour + wall.minute / 60) / 24
    return np.array([
        1.0, math.sin(a), math.cos(a), math.sin(2 * a), math.cos(2 * a),
        math.log1p(max(0, minute)) / WATCH_SCALE, nap, weekend_, slow, quiet, unclear,
    ])  # fmt: skip


def prior() -> tuple[np.ndarray, np.ndarray]:
    """What Drowse assumes before it knows you: about one chance in 60 a minute at 23:00, half an hour in."""
    mu = np.zeros(D)
    mu[0] = -4.9
    mu[1], mu[2] = 0.9 * math.sin(2 * math.pi * PEAK), 0.9 * math.cos(2 * math.pi * PEAK)
    mu[5] = 0.5  # the longer you watch, the sleepier
    mu[6] = -0.3  # just up from a nap: a little less sleepy
    mu[8], mu[9], mu[10] = 0.3, 0.2, 0.2  # slow, quiet, mumbled answers: sleepier
    return mu, np.diag(np.square(PRIOR_SD))


@dataclass
class Minute:
    """One minute of a session, as Drowse saw it. Only numbers: no sound, no words."""

    t: int
    wall: datetime
    input: bool = False  # the mouse or keyboard was used
    speech: int | None = None  # things you said that were not the show; None when it wasn't listening
    activity: float | None = None  # share of the minute with sound in the room; None without a microphone
    breath: float | None = None  # strength of a slow regular rhythm, 0 to 1
    answered: bool = False
    checking: bool = False
    observed: bool = True  # False for nights from Nodoff, where only the times are known
    slow: float = 0.0
    quiet: float = 0.0
    unclear: float = 0.0


def emission_logs(model: "Model", inputs, speech, activity, breath):
    """Per minute: how likely what was seen is if you were awake, and if asleep (log, up to a constant).

    Arrays; NaN means not observed. `inputs` is 1 or 0.
    """
    inputs, speech = np.asarray(inputs, float), np.asarray(speech, float)
    activity, breath = np.asarray(activity, float), np.asarray(breath, float)
    awake, asleep = np.zeros(len(inputs)), np.zeros(len(inputs))
    seen = ~np.isnan(inputs)
    used = seen & (inputs > 0)
    awake[used] += math.log(model.input_rate)
    asleep[used] += math.log(INPUT_WHILE_ASLEEP)
    awake[seen & ~used] += math.log1p(-model.input_rate)
    heard = ~np.isnan(speech)
    spoke = heard & (speech > 0)
    awake[spoke] += math.log(model.speech_awake)
    asleep[spoke] += math.log(model.speech_asleep)
    awake[heard & ~spoke] += math.log1p(-model.speech_awake)
    asleep[heard & ~spoke] += math.log1p(-model.speech_asleep)
    room = ~np.isnan(activity) & ~np.isnan(breath)
    if room.any():
        values = {"activity": _logit(activity[room]), "breath": breath[room]}
        ratio = np.zeros(int(room.sum()))
        for name, value in values.items():
            ratio += _normal_log(value, *model.room["awake"][name]) - _normal_log(value, *model.room["asleep"][name])
        awake[room] += np.clip(ratio * TEMPER, -ROOM_CAP, ROOM_CAP)
    return awake, asleep


def _normal_log(x, mean, sd):
    return -0.5 * ((x - mean) / sd) ** 2 - math.log(sd)


@dataclass
class Model:
    """What Drowse has learned about you."""

    mu: np.ndarray = None
    cov: np.ndarray = None
    input_rate: float = 1 / 30  # chance of using the mouse or keyboard in a minute while awake
    speech_awake: float = 0.08
    speech_asleep: float = 0.005
    room: dict = field(default_factory=lambda: deepcopy(ROOM_PRIOR))
    answers: dict = field(default_factory=lambda: dict(ANSWER_PRIOR))
    sessions: int = 0
    nights: int = 0  # sessions that ended asleep
    fitted: str = ""

    def __post_init__(self):
        if self.mu is None or self.cov is None:
            self.mu, self.cov = prior()
        self.mu, self.cov = np.asarray(self.mu, float), np.asarray(self.cov, float)

    def hazard(self, x: np.ndarray) -> float:
        """The chance of falling asleep in this minute, allowing for how unsure the weights are."""
        mean, var = float(self.mu @ x), float(x @ self.cov @ x)
        return float(sigmoid(mean / math.sqrt(1 + math.pi * var / 8)))

    def answer_z(self, latency: float, level: float, confidence: float) -> tuple[float, float, float]:
        """How slow, quiet and unclear an answer was, compared with your usual ones."""
        def z(value, name):
            mean, sd = self.answers[name]
            return float(np.clip((value - mean) / sd, -3, 3))

        return z(math.log(max(0.5, latency)), "latency"), -z(level, "level"), -z(confidence, "confidence")

    def to_json(self) -> dict:
        return {
            "mu": self.mu.tolist(), "cov": self.cov.tolist(), "input_rate": self.input_rate,
            "speech_awake": self.speech_awake, "speech_asleep": self.speech_asleep, "room": self.room,
            "answers": self.answers, "sessions": self.sessions, "nights": self.nights, "fitted": self.fitted,
        }  # fmt: skip

    @classmethod
    def from_json(cls, data: dict) -> "Model":
        model = cls(
            mu=np.array(data["mu"], float), cov=np.array(data["cov"], float), input_rate=float(data["input_rate"]),
            speech_awake=float(data["speech_awake"]), speech_asleep=float(data["speech_asleep"]),
            room={s: {k: tuple(v) for k, v in f.items()} for s, f in data["room"].items()},
            answers={k: tuple(v) for k, v in data["answers"].items()},
            sessions=int(data.get("sessions", 0)), nights=int(data.get("nights", 0)), fitted=str(data.get("fitted", "")),
        )  # fmt: skip
        if model.mu.shape != (D,) or model.cov.shape != (D, D):
            raise ValueError("a model for other features")
        return model

    # --- what to show ---

    def curve(self, samples: int = 1000, seed: int = 7) -> list[dict]:
        """The chance of falling asleep within 10 minutes, by clock time from 18:00 to 06:00,
        an hour into watching, with the range Drowse is 80% sure of."""
        rng = np.random.default_rng(seed)
        draws = rng.multivariate_normal(self.mu, self.cov, size=samples, method="cholesky")
        day = datetime(2026, 1, 6, 18, 0)  # a Tuesday: no weekend
        points = []
        for step in range(0, 12 * 4 + 1):
            start = day + timedelta(minutes=15 * step)
            X = np.array([covariates(start + timedelta(minutes=k), 60 + k, 0.0, 0.0) for k in range(10)])
            mean = 1 - np.prod(1 - sigmoid(X @ self.mu))
            spread = 1 - np.prod(1 - sigmoid(X @ draws.T), axis=0)
            low, high = np.percentile(spread, [10, 90])
            points.append({"clock": start.strftime("%H:%M"), "chance": round(float(mean), 4), "low": round(float(low), 4), "high": round(float(high), 4)})
        return points

    def explain(self) -> dict:
        """A few plain facts about what was learned."""
        mu, sd = self.mu, np.sqrt(np.diag(self.cov))
        prior_mu, _ = prior()
        room = 0.0
        for name in ("activity", "breath"):
            a, s = self.room["awake"][name], self.room["asleep"][name]
            room += abs(a[0] - s[0]) / math.sqrt((a[1] ** 2 + s[1] ** 2) / 2)
        return {
            "sessions": self.sessions, "nights": self.nights, "fitted": self.fitted,
            "touches_per_hour": round(60 * self.input_rate, 1),
            "room_tells": "clearly" if room > 1.5 else "somewhat" if room > 0.7 else "hardly",
            "after_nap": round(float(math.exp(mu[6])), 2), "after_nap_sure": bool(abs(mu[6]) > 2 * sd[6]),
            "weekend": round(float(math.exp(mu[7])), 2),
            "drowsy_answer": round(float(math.exp(mu[8] + mu[9] + mu[10])), 2),
            "learned": bool(self.sessions),
            "changed": bool(np.abs(mu - prior_mu).max() > 0.05),
        }  # fmt: skip


@dataclass
class Rule:
    longer_than: float  # minutes asleep
    chance: float
    sure: float
    min_gap: int
    longest: int


def rule(catch: str, bar_seconds: int, longest_gap: int) -> Rule:
    level = CATCH.get(catch, CATCH["balanced"])
    return Rule(max(1.0, level["delay"] - bar_seconds / 60), level["chance"], level["sure"], level["min_gap"], longest_gap)


@dataclass
class Answer:
    minute: int
    slow: float
    quiet: float
    unclear: float


class Belief:
    """Whether, and since when, you may have been asleep: from the last moment you were surely awake.

    `onsets[i]` is the chance you fell asleep in minute `since + i`, `awake` that you are still awake.
    """

    def __init__(self, model: Model, nap: float = 0.0, weekend_: float = 0.0):
        self.model = model
        self.nap, self.weekend = nap, weekend_
        self.answer: Answer | None = None
        self.confirm(-1)

    def confirm(self, minute: int) -> None:
        """Surely awake at the end of `minute`."""
        self.since = minute + 1
        self.awake = 1.0
        self.onsets: list[float] = []

    def answered(self, minute: int, slow: float, quiet: float, unclear: float) -> None:
        self.answer = Answer(minute, slow, quiet, unclear)

    def drowsiness(self, minute: int) -> tuple[float, float, float]:
        if not self.answer:
            return 0.0, 0.0, 0.0
        fade = math.exp(-max(0, minute - self.answer.minute) / ANSWER_FADE)
        return self.answer.slow * fade, self.answer.quiet * fade, self.answer.unclear * fade

    def covariates(self, minute: int, wall: datetime) -> np.ndarray:
        return covariates(wall, minute, self.nap, self.weekend, *self.drowsiness(minute))

    def step(self, row: Minute) -> float:
        """Take in one more minute. Fills in the row's drowsiness, returns the hazard used."""
        row.slow, row.quiet, row.unclear = self.drowsiness(row.t)
        h = self.model.hazard(covariates(row.wall, row.t, self.nap, self.weekend, row.slow, row.quiet, row.unclear))
        nan = float("nan")
        awake, asleep = emission_logs(
            self.model, [float(row.input) if row.observed else nan], [nan if row.speech is None else float(row.speech)],
            [nan if row.activity is None else row.activity], [nan if row.breath is None else row.breath],
        )  # fmt: skip
        self._advance(h, float(awake[0]), float(asleep[0]))
        return h

    def _advance(self, h: float, log_awake: float, log_asleep: float) -> None:
        top = max(log_awake, log_asleep)
        ea, es = math.exp(log_awake - top), math.exp(log_asleep - top)
        self.onsets = [p * es for p in self.onsets]
        self.onsets.append(self.awake * h * es)
        self.awake *= (1 - h) * ea
        total = self.awake + sum(self.onsets)
        if total <= 0 or not math.isfinite(total):
            self.awake, self.onsets = 1.0, [0.0] * len(self.onsets)
            return
        self.awake /= total
        self.onsets = [p / total for p in self.onsets]

    @property
    def asleep(self) -> float:
        return max(0.0, 1.0 - self.awake)

    def asleep_for(self, minute: int, minutes: float) -> float:
        """The chance that at the end of `minute` you have been asleep for at least `minutes`."""
        latest = minute + 0.5 - minutes  # falling asleep in minute m means asleep since about m + 0.5
        return sum(p for i, p in enumerate(self.onsets) if self.since + i <= latest)

    def onset(self, q: float) -> float | None:
        """The minute by which you had fallen asleep with chance q, if you are asleep now."""
        mass = sum(self.onsets)
        if mass <= 0:
            return None
        running = 0.0
        for i, p in enumerate(self.onsets):
            running += p
            if running >= q * mass:
                return self.since + i + 0.5
        return self.since + len(self.onsets) - 0.5

    def clone(self) -> "Belief":
        copy = Belief.__new__(Belief)
        copy.__dict__.update(self.__dict__)
        copy.onsets = list(self.onsets)
        return copy

    def should_ask(self, minute: int, rule_: Rule, since_sure: int, since_check: int) -> bool:
        """At the end of `minute`: has the time come to ask?"""
        if since_check < rule_.min_gap:
            return False
        if since_sure >= rule_.longest or self.asleep >= rule_.sure:
            return True
        return self.asleep_for(minute, rule_.longer_than) >= rule_.chance

    def minutes_until(self, minute: int, wall: datetime, rule_: Rule, since_sure: int, since_check: int) -> int:
        """If nothing happens from now on (no input, nothing heard), in how many minutes it will ask."""
        ahead = self.clone()
        quiet = math.log1p(-self.model.input_rate)
        for k in range(1, rule_.longest + 2):
            t = minute + k
            h = self.model.hazard(ahead.covariates(t, wall + timedelta(minutes=k)))
            ahead._advance(h, quiet, 0.0)
            if ahead.should_ask(t, rule_, since_sure + k, since_check + k):
                return k
        return rule_.longest


class Brain:
    """The current model, and when you last fell asleep (for naps)."""

    def __init__(self, model: Model | None = None, slept_at: datetime | None = None):
        self.model = model or Model()
        self.slept_at = slept_at

    def nap(self, wall: datetime) -> float:
        if not self.slept_at:
            return 0.0
        return nap_value((wall - self.slept_at).total_seconds() / 3600)

    def belief(self, wall: datetime) -> Belief:
        return Belief(self.model, self.nap(wall), weekend(wall))


# --- learning from past sessions ---


@dataclass
class Record:
    """A finished session, ready for fitting."""

    outcome: str  # "asleep" (missed check), "event" (said good night and the like) or "censored"
    last_awake: int  # last minute surely awake (-1: only at the start)
    detected: int  # asleep: minute of the missed check; event: minute it happened; censored: last minute
    X: np.ndarray  # covariates, one row per minute
    inputs: np.ndarray  # 1/0, NaN when not observed
    speech: np.ndarray
    activity: np.ndarray
    breath: np.ndarray
    weight: float = 1.0
    started: str = ""


def record(rows: list[Minute], outcome: str, last_awake: int, detected: int, nap: float, weekend_: float, weight=1.0, started="") -> Record:
    nan = float("nan")
    return Record(
        outcome=outcome, last_awake=last_awake, detected=detected, weight=weight, started=started,
        X=np.array([covariates(r.wall, r.t, nap, weekend_, r.slow, r.quiet, r.unclear) for r in rows]).reshape(len(rows), D),
        inputs=np.array([float(r.input) if r.observed else nan for r in rows]),
        speech=np.array([nan if r.speech is None else float(r.speech) for r in rows]),
        activity=np.array([nan if r.activity is None else r.activity for r in rows]),
        breath=np.array([nan if r.breath is None else r.breath for r in rows]),
    )  # fmt: skip


def _weights(rec: Record, model: Model, w: np.ndarray):
    """Per minute: (fell asleep in it, stayed awake through it, awake, asleep), as expected values."""
    T = len(rec.X)
    fell, stayed = np.zeros(T), np.zeros(T)
    awake, asleep = np.ones(T), np.zeros(T)
    if rec.outcome == "censored":
        stayed[:] = 1
        return fell, stayed, awake, asleep
    if rec.outcome == "event":
        e = min(max(rec.detected, 0), T - 1)
        stayed[:e] = 1
        fell[e] = 1
        return fell, stayed, awake, asleep
    first = min(max(rec.last_awake + 1, 0), T - 1)
    last = min(max(rec.detected, first), T - 1)
    stayed[:first] = 1
    window = slice(first, last + 1)
    h = sigmoid(rec.X[window] @ w)
    la, ls = emission_logs(model, rec.inputs[window], rec.speech[window], rec.activity[window], rec.breath[window])
    survive = np.concatenate([[0.0], np.cumsum(np.log1p(-h))])[:-1]
    before = np.concatenate([[0.0], np.cumsum(la)])[:-1]
    after = np.cumsum(ls[::-1])[::-1]
    log_post = survive + np.log(h) + before + after
    q = np.exp(log_post - log_post.max())
    q /= q.sum()
    at_risk = np.cumsum(q[::-1])[::-1]
    fell[window] = q
    stayed[window] = at_risk - q
    awake[window] = at_risk - q
    asleep[window] = 1 - (at_risk - q)
    awake[last + 1:], asleep[last + 1:] = 0, 1  # the bar of the missed check
    return fell, stayed, awake, asleep


def _logistic(X, fell, stayed, mu0, precision, w):
    """Newton's method for the most likely weights; returns them and the Laplace covariance."""
    n = fell + stayed
    hessian = precision
    for _ in range(40):
        p = sigmoid(X @ w)
        gradient = X.T @ (fell - n * p) - precision @ (w - mu0)
        hessian = (X * (n * p * (1 - p))[:, None]).T @ X + precision
        step = np.linalg.solve(hessian, gradient)
        w = w + np.clip(step, -2, 2)
        if np.abs(step).max() < 1e-7:
            break
    p = sigmoid(X @ w)
    hessian = (X * (n * p * (1 - p))[:, None]).T @ X + precision
    return w, np.linalg.inv(hessian)


def _beta(hits, total, a, b):
    return float((a + hits) / (a + b + total))


def _gaussian(values, weights, prior_, strength=10.0):
    mean0, sd0 = prior_
    total = float(weights.sum())
    if total <= 0:
        return prior_
    mean = (strength * mean0 + float(weights @ values)) / (strength + total)
    spread = strength * sd0**2 + float(weights @ (values - mean) ** 2) + strength * (mean0 - mean) ** 2
    return (round(mean, 4), round(max(0.03, math.sqrt(spread / (strength + total))), 4))


def fit(records: list[Record], answers: list[tuple[float, float, float]] = (), rounds: int = 4) -> Model:
    """Learn from finished sessions, oldest first. `answers`: (latency s, level dB, confidence) of past answers."""
    model = Model()
    mu0, cov0 = prior()
    precision = np.linalg.inv(cov0)
    model.answers = _answer_stats(answers)
    usable = [r for r in records if len(r.X)]
    if not usable:
        return model
    fade = np.array([FADE ** (len(usable) - 1 - i) for i in range(len(usable))]) * np.array([r.weight for r in usable])
    w = mu0.copy()
    X = np.vstack([r.X for r in usable])
    for _ in range(rounds):
        parts = [_weights(r, model, w) for r in usable]
        scale = np.concatenate([np.full(len(r.X), f) for r, f in zip(usable, fade)])
        fell = np.concatenate([p[0] for p in parts]) * scale
        stayed = np.concatenate([p[1] for p in parts]) * scale
        awake = np.concatenate([p[2] for p in parts]) * scale
        asleep = np.concatenate([p[3] for p in parts]) * scale
        w, cov = _logistic(X, fell, stayed, mu0, precision, w)
        model.mu, model.cov = w, cov
        _learn_signals(model, usable, awake, asleep)
    model.sessions = len(usable)
    model.nights = sum(r.outcome == "asleep" for r in usable)
    model.fitted = datetime.now().isoformat(timespec="seconds")
    return model


def _learn_signals(model: Model, records: list[Record], awake: np.ndarray, asleep: np.ndarray) -> None:
    inputs = np.concatenate([r.inputs for r in records])
    speech = np.concatenate([r.speech for r in records])
    activity = np.concatenate([r.activity for r in records])
    breath = np.concatenate([r.breath for r in records])
    seen = ~np.isnan(inputs)
    model.input_rate = _beta(float(awake[seen] @ inputs[seen]), float(awake[seen].sum()), 1, 29)
    heard = ~np.isnan(speech)
    spoke = (speech[heard] > 0).astype(float)
    model.speech_awake = _beta(float(awake[heard] @ spoke), float(awake[heard].sum()), 1, 11)
    model.speech_asleep = _beta(float(asleep[heard] @ spoke), float(asleep[heard].sum()), 0.1, 20)
    room = ~np.isnan(activity) & ~np.isnan(breath)
    for state, weights in (("awake", awake[room]), ("asleep", asleep[room])):
        model.room[state] = {
            "activity": _gaussian(_logit(activity[room]), weights, ROOM_PRIOR[state]["activity"]),
            "breath": _gaussian(breath[room], weights, ROOM_PRIOR[state]["breath"]),
        }


def _answer_stats(answers) -> dict:
    stats = dict(ANSWER_PRIOR)
    if not answers:
        return stats
    values = np.array(answers, float)
    ones = np.ones(len(values))
    stats["latency"] = _gaussian(np.log(np.maximum(0.5, values[:, 0])), ones, ANSWER_PRIOR["latency"], 5)
    stats["level"] = _gaussian(values[:, 1], ones, ANSWER_PRIOR["level"], 5)
    stats["confidence"] = _gaussian(values[:, 2], ones, ANSWER_PRIOR["confidence"], 5)
    return stats


def simulate_user(rng: random.Random, start: datetime, true_hazard, minutes: int = 300):
    """For tests: the minute a made-up viewer falls asleep, given a hazard function of (wall, minute)."""
    for m in range(minutes):
        if rng.random() < true_hazard(start + timedelta(minutes=m), m):
            return m
    return None
