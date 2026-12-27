"""Settings, storage and who may talk to the app."""

import json
import urllib.error
import urllib.request

import pytest

from drowse.config import Store
from drowse.server import extension_origin, serve


class FakeApp:
    def routes(self):
        return ({"/report": lambda b: {"got": b}, "/resumed": lambda b: {}}, {"/api/settings": self.bad, "/api/clear": lambda b: {}}, {"/api/state": lambda: {"ok": True}})

    def bad(self, body): raise ValueError("bad")
    def on_resumed(self, body): return {}
    def on_settings(self, body): raise ValueError("bad")
    def on_clear(self, body): return {}
    def on_trial(self, body): return {}
    def state(self): return {"ok": True}


@pytest.fixture(scope="module")
def port():
    server = serve(FakeApp(), 47698)
    yield 47698
    server.shutdown()


def call(port, path, origin=None, host=None, body=b"{}"):
    headers = {k: v for k, v in {"Origin": origin, "Host": host}.items() if v}
    request = urllib.request.Request(f"http://127.0.0.1:{port}{path}", body, headers)
    try:
        return urllib.request.urlopen(request).status
    except urllib.error.HTTPError as error:
        return error.code


def test_only_the_extension_may_report(port):
    assert call(port, "/report", extension_origin()) == 200
    assert call(port, "/report", "https://evil.example") == 403
    assert call(port, "/report") == 403


def test_only_the_settings_page_may_change_settings(port):
    own = f"http://127.0.0.1:{port}"
    assert call(port, "/api/clear", own) == 200
    assert call(port, "/api/clear", extension_origin()) == 403
    assert call(port, "/api/settings", own) == 400
    assert call(port, "/api/clear", own, host="evil.example") == 403


def test_settings_survive_a_restart_and_bad_values_do_not_stick(tmp_path):
    store = Store(tmp_path)
    store.save_settings({"longest_gap_min": 30, "night_start": "22:30", "catch": "fast"})
    with pytest.raises(ValueError):
        store.save_settings({"longest_gap_min": 60, "bar_seconds": 0})
    with pytest.raises(ValueError):
        store.save_settings({"night_end": "25:00"})
    with pytest.raises(ValueError):
        store.save_settings({"catch": "sometimes"})
    with pytest.raises(ValueError):
        store.save_settings({"tonight": "maybe"})
    again = Store(tmp_path).settings
    assert (again.longest_gap_min, again.night_start, again.catch) == (30, "22:30", "fast")


def test_damaged_files_do_not_stop_the_app(tmp_path):
    (tmp_path / "settings.json").write_text('{"longest_gap_min": "soon", "bar_seconds": 60, "tonight_until": "Tuesday"}')
    (tmp_path / "history.json").write_text("{half")
    store = Store(tmp_path)
    assert (store.settings.longest_gap_min, store.settings.bar_seconds, store.history) == (45, 60, [])
    assert store.settings.tonight_until == ""


def test_bookmarks(tmp_path):
    Store(tmp_path).set_bookmark("s1", {"position": 5})
    assert Store(tmp_path).bookmarks == {"s1": {"position": 5}}
    Store(tmp_path).clear_bookmark("s1")
    assert json.loads((tmp_path / "bookmarks.json").read_text()) == {}


def test_netflix_buttons_can_be_switched_off(tmp_path):
    Store(tmp_path).save_settings({"next_episode": False})
    settings = Store(tmp_path).settings
    assert (settings.still_here, settings.skip_intro, settings.next_episode) == (True, True, False)
    with pytest.raises(ValueError):
        settings.update({"skip_intro": "yes"})


def test_the_switch_for_tonight_is_remembered(tmp_path):
    Store(tmp_path).save_settings({"tonight": "off", "tonight_until": "2026-12-28T08:00:00"})
    settings = Store(tmp_path).settings
    assert (settings.tonight, settings.tonight_until) == ("off", "2026-12-28T08:00:00")


def test_settings_from_nodoff_carry_over(tmp_path):
    (tmp_path / "settings.json").write_text('{"enabled": true, "first_check_min": 30, "interval_min": 20, "smart_first": true, "night_start": "20:00", "duck_volume": 0.45}')
    settings = Store(tmp_path).settings
    assert (settings.scheduled, settings.tonight, settings.night_start, settings.duck_volume) == (True, "", "20:00", 0.45)
    (tmp_path / "settings.json").write_text('{"enabled": false, "night_start": "20:00"}')
    assert Store(tmp_path).settings.scheduled is False  # Nodoff was switched off: only when switched on


def test_nights_for_the_chart():
    from drowse.app import nights

    history = [
        {"reason": "no_answer", "started": "2026-12-20T23:00:00", "awake": "2026-12-20T23:30:00",
         "asked": "2026-12-20T23:50:00", "shutdown": "2026-12-20T23:52:00", "onset": "2026-12-20T23:41:00", "nap": True},
        {"reason": "said_no", "started": "2026-12-21T23:00:00", "shutdown": "2026-12-21T23:20:00"},
        {"reason": "no_answer", "started": "2026-12-22T23:00:00"},
    ]  # fmt: skip
    found = nights(history)
    assert len(found) == 1
    assert (found[0]["from"], found[0]["to"], found[0]["onset"], found[0]["nap"]) == (30.0, 50.0, 41.0, True)
