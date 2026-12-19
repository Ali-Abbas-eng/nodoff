from nodoff import startup


def test_turning_off_sticks(tmp_path, monkeypatch):
    monkeypatch.setattr(startup, "STARTUP", tmp_path / "Nodoff.lnk")
    startup.enable()
    assert startup.enabled() and startup.STARTUP.stat().st_size > 0
    startup.disable()
    startup.disable()
    assert not startup.enabled()
