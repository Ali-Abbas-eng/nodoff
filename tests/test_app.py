"""Settings, storage and who may talk to the app."""

import json
import urllib.error
import urllib.request

import pytest

from nodoff.config import Store
from nodoff.server import extension_origin, serve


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
    store.save_settings({"interval_min": 15, "night_start": "22:30"})
    with pytest.raises(ValueError):
        store.save_settings({"interval_min": 10, "bar_seconds": 0})
    with pytest.raises(ValueError):
        store.save_settings({"night_end": "25:00"})
    assert (Store(tmp_path).settings.interval_min, Store(tmp_path).settings.night_start) == (15, "22:30")


def test_damaged_files_do_not_stop_the_app(tmp_path):
    (tmp_path / "settings.json").write_text('{"interval_min": "soon", "bar_seconds": 60}')
    (tmp_path / "history.json").write_text("{half")
    store = Store(tmp_path)
    assert (store.settings.interval_min, store.settings.bar_seconds, store.history) == (20, 60, [])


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


def test_the_switch_is_remembered(tmp_path):
    assert not Store(tmp_path).knows_switch
    Store(tmp_path).save_settings({"enabled": False})
    assert Store(tmp_path).knows_switch and Store(tmp_path).settings.enabled is False
