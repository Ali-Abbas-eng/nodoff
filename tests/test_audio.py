from nodoff.audio import quietest_choice, rank

HEADSET, LAPTOP = "Microphone (PRO X 2 LIGHTSPEED)", "Microphone Array (Realtek(R) Audio)"


def test_headset_is_tried_first():
    assert rank(HEADSET) < rank(LAPTOP)
    assert rank(LAPTOP, "realtek") < rank(HEADSET, "realtek")


def test_a_silent_bedroom_does_not_look_like_a_broken_microphone():
    assert quietest_choice({HEADSET: 0.5, LAPTOP: 0.4}) == LAPTOP
    assert quietest_choice({HEADSET: 0.5}) == HEADSET
    assert quietest_choice({HEADSET: 0.0, LAPTOP: 0.0}) is None
    assert quietest_choice({}) is None
