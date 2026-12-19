import json

from nodoff import browsers
from nodoff.browsers import EXTENSION_ID, Kind, profiles


def make_profile(root, folder, settings):
    (root / folder).mkdir(parents=True)
    (root / folder / "Preferences").write_text(json.dumps({"extensions": {"settings": settings}}))


def test_profile_states(tmp_path):
    make_profile(tmp_path, "Default", {EXTENSION_ID: {"path": "C:/x"}})
    make_profile(tmp_path, "Profile 1", {})
    make_profile(tmp_path, "Profile 2", {EXTENSION_ID: {"path": "C:/x", "disable_reasons": [1]}})
    (tmp_path / "Local State").write_text(json.dumps({"profile": {"info_cache": {"Profile 1": {"name": "Work"}}}}))
    kind = Kind("x", "X", "x.exe", ("X",), str(tmp_path), "x://extensions", ())
    assert profiles(kind) == [
        {"name": "Default", "state": "on"}, {"name": "Work", "state": "missing"}, {"name": "Profile 2", "state": "off"},
    ]  # fmt: skip


def test_finds_this_pcs_browsers():
    found = {b["id"] for b in browsers.find()}
    assert "edge" in found or "chrome" in found or "vivaldi" in found
