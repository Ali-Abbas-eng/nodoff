from nodoff import startup


def test_turning_off_sticks(tmp_path, monkeypatch):
    monkeypatch.setattr(startup, "MENU", tmp_path / "menu.lnk")
    monkeypatch.setattr(startup, "STARTUP", tmp_path / "startup.lnk")
    startup.MENU.write_bytes(b"shortcut")
    startup.enable()
    assert startup.enabled()
    startup.disable()
    startup.disable()
    assert not startup.enabled() and startup.MENU.exists()
