"""Learns how long you usually take to fall asleep.

Each night that ends with an unanswered check tells us a range: you were last awake at
the final answer (or mouse or key), and asleep by the check you missed. Both are counted
in minutes from when you started watching.

The first check goes at the middle of recent nights. Like halving a search range, that
puts about half of future checks just before you fall asleep and half just after, so
every night narrows the range a little more. Recent nights count for more, so the
estimate follows you if your habits change.
"""

from datetime import datetime

NEEDED = 3  # nights before the estimate is used
RECENT = 30  # nights looked at
FADE = 0.85  # how much less each older night counts
LOWEST, HIGHEST = 10, 120  # minutes


def nights(history: list[dict]) -> list[dict]:
    """Nights with a known range, oldest first: date, from, to, middle (minutes)."""
    found = []
    for night in history:
        if night.get("reason") != "no_answer":
            continue
        try:
            started = datetime.fromisoformat(night["started"])
            awake = datetime.fromisoformat(night["awake"])
            asked = datetime.fromisoformat(night["asked"])
        except (KeyError, TypeError, ValueError):
            continue
        low = (awake - started).total_seconds() / 60
        high = (asked - started).total_seconds() / 60
        if 0 <= low <= high <= 600:
            found.append({
                "date": night["shutdown"], "from": round(low, 1), "to": round(high, 1),
                "middle": round((low + high) / 2, 1), "show": night.get("show", ""),
            })  # fmt: skip
    return found[-RECENT:]


def _weighted_quantile(values: list[float], weights: list[float], q: float) -> float:
    pairs = sorted(zip(values, weights))
    total, running = sum(weights), 0.0
    for value, weight in pairs:
        running += weight
        if running >= q * total:
            return value
    return pairs[-1][0]


def estimate(history: list[dict]) -> dict | None:
    """When to ask first, or None until there are enough nights."""
    known = nights(history)
    if len(known) < NEEDED:
        return {"minutes": None, "nights": len(known), "needed": NEEDED, "points": known}
    middles = [n["middle"] for n in known]
    weights = [FADE ** (len(known) - 1 - i) for i in range(len(known))]
    median = _weighted_quantile(middles, weights, 0.5)
    minutes = int(min(HIGHEST, max(LOWEST, 5 * round(median / 5))))
    return {
        "minutes": minutes, "nights": len(known), "needed": NEEDED, "points": known,
        "low": _weighted_quantile(middles, weights, 0.25), "high": _weighted_quantile(middles, weights, 0.75),
    }  # fmt: skip
