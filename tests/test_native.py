import io
import json
import os
import struct
import subprocess
import sys
import time
from pathlib import Path

import pytest

from drowse import native

URL = "https://www.netflix.com/watch/81234?trackId=1"


def framed(message) -> bytes:
    data = json.dumps(message).encode()
    return struct.pack("<I", len(data)) + data


def test_messages_are_framed_by_length():
    out = io.BytesIO()
    native.write_message(out, {"ok": True, "text": "é"})
    out.seek(0)
    assert native.read_message(out) == {"ok": True, "text": "é"}
    assert native.read_message(io.BytesIO(b"")) is None
    with pytest.raises(ValueError):
        native.read_message(io.BytesIO(struct.pack("<I", 1 << 21)))
    with pytest.raises(ValueError):
        native.read_message(io.BytesIO(framed([1, 2])))


@pytest.mark.parametrize("url, ok", [
    (URL, True), ("https://www.youtube.com/watch?v=abc&t=95s", True),
    ("http://www.netflix.com/browse", False), ("https://netflix.com.evil.example/", False),
    ("https://user:pw@www.netflix.com/", False), ("https://www.netflix.com/" + "a" * 2100, False),
    ("file:///C:/Windows/notepad.exe", False), (None, False), (42, False),
])  # fmt: skip
def test_only_netflix_and_youtube_pages(url, ok):
    assert native.allowed(url) is ok


def test_starts_the_app_the_way_it_noted(tmp_path):
    exe = tmp_path / "electron.exe"
    exe.write_bytes(b"MZ")
    (tmp_path / "launch.json").write_text(json.dumps({"exe": str(exe), "args": ["D:\\drowse\\app"]}))
    started = []
    assert native.handle({"open": URL}, tmp_path, started.append) == {"ok": True}
    assert started == [[str(exe), "D:\\drowse\\app", f"--open={URL}"]]
    assert native.handle({"ping": True}, tmp_path, started.append) == {"ok": True}
    assert not native.handle({"open": "https://example.com/"}, tmp_path, started.append)["ok"]
    assert len(started) == 1


def test_a_missing_app_is_an_answer_not_a_crash(tmp_path):
    assert "didn't start" in native.handle({"open": URL}, tmp_path, lambda c: None)["error"]  # no launch.json
    (tmp_path / "launch.json").write_text(json.dumps({"exe": str(tmp_path / "gone.exe")}))
    assert not native.handle({"open": URL}, tmp_path, lambda c: None)["ok"]
    (tmp_path / "launch.json").write_text(json.dumps({"exe": sys.executable.replace(".exe", ".bat")}))
    assert not native.handle({"open": URL}, tmp_path, lambda c: None)["ok"]


def test_only_the_drowse_extension_may_ask(tmp_path):
    out = io.BytesIO()
    assert native.main(["chrome-extension://someoneelse/"], io.BytesIO(framed({"ping": True})), out, tmp_path) == 1
    out.seek(0)
    assert not native.read_message(out)["ok"]
    out = io.BytesIO()
    assert native.main([native.ORIGIN, "--parent-window=0"], io.BytesIO(framed({"ping": True})), out, tmp_path) == 0
    out.seek(0)
    assert native.read_message(out) == {"ok": True}


def test_what_the_browsers_are_told(tmp_path):
    files = native.host_files(Path("D:/drowse"), Path("C:/rt/python.exe"), tmp_path)
    script, manifest = files[tmp_path / "native" / "drowse-host.cmd"], json.loads(files[tmp_path / "native" / f"{native.NAME}.json"])
    assert '"C:\\rt\\python.exe" -m drowse.native %*' in script and 'cd /d "D:\\drowse"' in script
    assert manifest == {
        "name": "com.drowse.app", "description": "Opens Netflix and YouTube in the Drowse app",
        "path": str(tmp_path / "native" / "drowse-host.cmd"), "type": "stdio",
        "allowed_origins": ["chrome-extension://cmdgmfhaelhemglikmcnanddiblekkoc/"],
    }  # fmt: skip
    keys = native.registry_keys(["chrome", "vivaldi", "edge", "firefox"])
    assert keys == [
        r"Software\Google\Chrome\NativeMessagingHosts\com.drowse.app",
        r"Software\Vivaldi\NativeMessagingHosts\com.drowse.app",
        r"Software\Microsoft\Edge\NativeMessagingHosts\com.drowse.app",
    ]


def test_only_the_real_install_registers(tmp_path, monkeypatch):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    monkeypatch.delenv("DROWSE_TEST", raising=False)
    assert native.should_register(tmp_path / "Drowse")
    assert not native.should_register(tmp_path / "somewhere-else")
    monkeypatch.setenv("DROWSE_TEST", "1")
    assert not native.should_register(tmp_path / "Drowse")


def run_host(home: Path, message) -> dict:
    env = {**os.environ, "DROWSE_HOME": str(home)}
    done = subprocess.run(
        [sys.executable, "-m", "drowse.native", native.ORIGIN, "--parent-window=0"],
        input=framed(message), capture_output=True, env=env, timeout=60, cwd=Path(__file__).parent.parent,
    )  # fmt: skip
    return native.read_message(io.BytesIO(done.stdout))


def test_the_host_as_the_browser_runs_it(tmp_path):
    assert run_host(tmp_path, {"ping": True}) == {"ok": True}
    marker = tmp_path / "opened.txt"
    stand_in = f"import sys; open(r'{marker}', 'w').write(sys.argv[-1])"
    (tmp_path / "launch.json").write_text(json.dumps({"exe": sys.executable, "args": ["-c", stand_in]}))
    assert run_host(tmp_path, {"open": URL}) == {"ok": True}
    for _ in range(100):
        if marker.exists() and marker.read_text():
            break
        time.sleep(0.1)
    assert marker.read_text() == f"--open={URL}"  # started on its own, with the page to open
