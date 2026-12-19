import numpy as np

from nodoff.audio import RATE, Resampler
from nodoff.intents import own_words


def tone(freq, seconds=1.0, rate=48000):
    t = np.arange(int(rate * seconds)) / rate
    return (np.sin(2 * np.pi * freq * t) * 10000).astype(np.int16)


def resample(samples, rate=48000, chunk=480):
    r = Resampler(rate)
    return np.concatenate([r.push(samples[i : i + chunk]) for i in range(0, len(samples), chunk)])


def test_length_and_speech_band_survive():
    for rate in (48000, 44100):
        out = resample(tone(1000, rate=rate), rate, chunk=rate // 100)
        assert abs(len(out) - RATE) <= 2
        assert 0.9 < np.abs(out[200:-200]).max() / 10000 < 1.05


def test_too_high_to_keep_is_removed():
    out = resample(tone(12000))
    assert np.abs(out[200:-200]).max() < 300


def test_own_words():
    assert own_words("where were you yes", "where were you last night") == "yes"
    assert own_words("yes I am awake", "") == "yes i am awake"
    assert own_words("we have to go", "we have to go") == ""
