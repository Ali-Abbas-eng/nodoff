from drowse.audio import quietest_choice, rank

HEADSET, LAPTOP = "Microphone (PRO X 2 LIGHTSPEED)", "Microphone Array (Realtek(R) Audio)"


def test_headset_is_tried_first():
    assert rank(HEADSET) < rank(LAPTOP)
    assert rank(LAPTOP, "realtek") < rank(HEADSET, "realtek")


def test_a_silent_bedroom_does_not_look_like_a_broken_microphone():
    assert quietest_choice({HEADSET: 0.5, LAPTOP: 0.4}) == LAPTOP
    assert quietest_choice({HEADSET: 0.5}) == HEADSET
    assert quietest_choice({HEADSET: 0.0, LAPTOP: 0.0}) is None
    assert quietest_choice({}) is None


def _minute(meter, make, seconds=60):
    for i in range(seconds * 100):  # 10 ms frames
        mic, show = make(i)
        meter.add(mic, show)
    return meter.take()


def test_the_room_meter_hears_the_room_and_not_the_show():
    import numpy as np

    from drowse.audio import RoomMeter

    rng = np.random.default_rng(3)
    loud_show = lambda i: (lambda show: (0.3 * show + rng.normal(0, 5, 160), show))(rng.normal(0, 3000, 160))  # noqa: E731
    meter = RoomMeter()
    _minute(meter, loud_show)  # settles on how much of the show the microphone hears
    assert abs(meter.leak - 0.3) < 0.03
    assert _minute(meter, loud_show).activity < 0.01

    def moving(i):
        mic, show = loud_show(i)
        return (mic + rng.normal(0, 2500, 160), show) if i % 100 < 25 else (mic, show)

    assert 0.15 < _minute(meter, moving).activity < 0.35
    assert _minute(meter, lambda i: (rng.normal(0, 3, 160), np.zeros(160)), seconds=20) is None  # too little heard


def test_breathing_has_a_rhythm():
    import math

    import numpy as np

    from drowse.audio import RoomMeter, periodicity

    rng = np.random.default_rng(4)
    quiet = np.zeros(160)
    breathing = lambda i: (rng.normal(0, 30 + 270 * (1 + math.sin(2 * math.pi * i / 400)), 160), quiet)  # noqa: E731
    assert _minute(RoomMeter(), breathing).breath > 0.6
    steady = lambda i: (rng.normal(0, 300, 160), quiet)  # noqa: E731
    assert _minute(RoomMeter(), steady).breath < 0.3
    assert periodicity(np.zeros(600)) == 0.0 and periodicity(np.ones(10)) == 0.0
