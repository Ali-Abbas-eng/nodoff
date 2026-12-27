"""Turns what was heard into what was meant. English only."""

import re
from dataclasses import dataclass
from difflib import SequenceMatcher

AWAKE, ASLEEP, SNOOZE, AFTER_EPISODE, STOP_TONIGHT, SHUTDOWN_NOW, CANCEL, UNCLEAR = (
    "awake", "asleep", "snooze", "after_episode", "stop_tonight", "shutdown_now", "cancel", "unclear",
)  # fmt: skip
SLEEP_ON, SLEEP_OFF = "sleep_on", "sleep_off"  # the switch, for tonight


@dataclass(frozen=True)
class Intent:
    kind: str
    minutes: int = 0


# Whisper invents these when it is given breathing, hum or music.
HALLUCINATIONS = {
    "you", "thank you", "thanks", "thank you very much", "thank you so much", "bye", "bye bye", "so",
    "thanks for watching", "thank you for watching", "please subscribe", "the end", "music", "applause",
    "subtitles by the amara org community",
}  # fmt: skip

_UNITS = (
    "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen "
    "sixteen seventeen eighteen nineteen"
).split()
_TENS = {word: 10 * n for n, word in enumerate("twenty thirty forty fifty sixty seventy eighty ninety".split(), 2)}
_NUMBERS = {word: n for n, word in enumerate(_UNITS)} | _TENS

# "Switch off sleep mode" must not read as "switch off" (the PC), so these come first.
_SLEEP_OFF = re.compile(
    r"\bsleep mode (is )?(off|of)\b|\b(turn|switch|put|shut) off (the )?sleep mode\b"
    r"|\b(stop|end|disable|deactivate|cancel|no) (the )?sleep mode\b|\bno limits\b"
)
_SLEEP_ON = re.compile(
    r"\bsleep mode (is )?on\b|\b(turn|switch|put) on (the )?sleep mode\b|\b(turn|switch|put) (the )?sleep mode on\b"
    r"|\b(start|enable|activate|begin) (the )?sleep mode\b"
)
_AFTER_EPISODE = re.compile(
    r"\b(after|end of|finish)\b.*\b(this|the|that)? ?(episode|one|show|movie|film)\b"
)
_STOP_TONIGHT = re.compile(
    r"\b(stop|quit|don t|do not|no more)\b.*\b(ask|asking|checks?|checking|bother|bothering)\b"
    r"|\bleave me alone\b|\bnot tonight\b"
)
_SHUTDOWN = re.compile(
    r"\b(shut|turn|power|switch)( (it|the|this|my|computer|pc|laptop|everything))* (down|off)\b|\bshutdown\b"
)
_NEGATED = re.compile(r"\b(don t|do not|not|never)\b.*\b(shut|shutdown|turn|power|switch)\b")
_STILL_AWAKE = re.compile(
    r"\b(not (asleep|sleeping|sleepy|tired)|(didn t|haven t|did not|have not) (fall|fallen|slept|sleep)"
    r"|(i m|i am|am|still|wide) (still )?(awake|up|here|watching|watch)|awake|still watching|keep (it )?(going|playing|watching)"
    r"|don t stop|carry on|not yet)\b"
)
_ASLEEP = re.compile(
    r"\b(good ?night|night night|not watching|not awake|going to (sleep|bed)|go(nna)? (sleep|to bed)|sleeping"
    r"|asleep|i m (done|tired|sleepy))\b"
)
_YES = re.compile(
    r"\b(yes|yeah|yep|yup|yah|ya|yea|aye|sure|of course|absolutely|definitely|certainly|indeed|ok|okay"
    r"|i am|i m here|affirmative|correct|right|uh huh|mm ?hmm?|mhm|continue|go on|i do|you bet|totally)\b"
)
_NO = re.compile(r"\b(no|nope|nah|negative)\b")
_CANCEL = re.compile(r"\b(stop|cancel|wait|hold on|abort|undo|never ?mind|don t|do not)\b")


def normalise(text: str) -> str:
    return " ".join(re.sub(r"[^a-z0-9]+", " ", text.lower().replace("’", "'")).split())


def _minutes(text: str) -> int:
    """'give me forty five more minutes' -> 45. Returns 0 when there is no duration."""
    if not re.search(r"\b(minutes?|mins?|hours?)\b", text):
        return 0
    per_unit = 60 if re.search(r"\bhours?\b", text) else 1
    if re.search(r"\bhalf (an |a )?hour\b", text):
        return 30
    total, found = 0, False
    for word in text.split():
        if word.isdigit():
            total, found = total + int(word), True
        elif word in _NUMBERS:
            total, found = total + _NUMBERS[word], True
    if not found and re.search(r"\b(an|another|one more) hour\b", text):
        total, found = 1, True
    if not found:
        return 0
    minutes = total * per_unit
    if per_unit == 60 and re.search(r"\band a half\b", text):
        minutes += 30
    return max(1, min(minutes, 240))


def parse(text: str) -> Intent | None:
    """None means nothing was really said. UNCLEAR means words, but no known meaning."""
    said = normalise(text)
    if not said or said in HALLUCINATIONS:
        return None
    if _SLEEP_OFF.search(said):
        return Intent(SLEEP_OFF)
    if _SLEEP_ON.search(said):
        return Intent(SLEEP_ON)
    if minutes := _minutes(said):
        return Intent(SNOOZE, minutes)
    if _STOP_TONIGHT.search(said):
        return Intent(STOP_TONIGHT)
    if _AFTER_EPISODE.search(said):
        return Intent(AFTER_EPISODE)
    if _SHUTDOWN.search(said):
        return Intent(AWAKE) if _NEGATED.search(said) else Intent(SHUTDOWN_NOW)
    # "no, I'm still awake" must win over its own "no".
    if re.search(r"\bnot (watching|awake)\b", said):
        return Intent(ASLEEP)
    if _STILL_AWAKE.search(said):
        return Intent(AWAKE)
    if _ASLEEP.search(said):
        return Intent(ASLEEP)
    yes, no = _YES.search(said), _NO.search(said)
    if no and _CANCEL.search(said):
        return Intent(CANCEL)
    if no and not yes:
        return Intent(ASLEEP)
    if yes:
        return Intent(AWAKE)
    if _CANCEL.search(said):
        return Intent(CANCEL)
    return Intent(UNCLEAR)


def own_words(heard: str, playing: str) -> str:
    """What the microphone heard, minus the words that came out of the speakers at that moment."""
    mic, show = normalise(heard).split(), normalise(playing).split()
    if not show:
        return " ".join(mic)
    keep = [True] * len(mic)
    for block in SequenceMatcher(None, mic, show, autojunk=False).get_matching_blocks():
        for i in range(block.a, block.a + block.size):
            keep[i] = False
    return " ".join(word for word, k in zip(mic, keep) if k)


def is_echo(heard: str, playing: str) -> bool:
    """True if what the microphone heard is really the show coming out of the speakers."""
    mic, show = normalise(heard), normalise(playing)
    if not mic or not show:
        return False
    if f" {mic} " in f" {show} ":
        return True
    mic_words, show_words = mic.split(), show.split()
    matched = sum(b.size for b in SequenceMatcher(None, mic_words, show_words, autojunk=False).get_matching_blocks())
    return len(mic_words) >= 3 and matched / len(mic_words) >= 0.6
