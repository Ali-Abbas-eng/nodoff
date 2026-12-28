import shutil
import subprocess
from pathlib import Path

import pytest


@pytest.mark.skipif(not shutil.which("node"), reason="needs Node.js")
def test_switch_to_the_app_rules():
    done = subprocess.run(["node", "--test", str(Path(__file__).with_name("extension.test.mjs"))], capture_output=True, text=True, timeout=120)
    assert done.returncode == 0, done.stdout + done.stderr


@pytest.mark.skipif(not shutil.which("node"), reason="needs Node.js")
def test_stream_playlists():
    done = subprocess.run(["node", "--test", str(Path(__file__).with_name("streams.test.mjs"))], capture_output=True, text=True, timeout=120)
    assert done.returncode == 0, done.stdout + done.stderr
