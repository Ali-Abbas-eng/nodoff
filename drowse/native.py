"""Lets the browser extension open the Drowse app: a native messaging host.

On Netflix or YouTube in a browser, the extension's corner card asks whether to switch to the
app. If so, the browser starts this host (it never runs otherwise), hands it the page's address,
and closes the tab once the app is on its way. Only Netflix and YouTube addresses get through, and
only to the Drowse app.
"""

import json
import logging
import os
import struct
import subprocess
import sys
from pathlib import Path
from urllib.parse import urlsplit

from .browsers import EXTENSION_ID
from .config import HOME

log = logging.getLogger(__name__)

NAME = "com.drowse.app"
ORIGIN = f"chrome-extension://{EXTENSION_ID}/"
SITES = {"www.netflix.com", "www.youtube.com"}
LAUNCH = "launch.json"  # how to start the app; the app writes it each time it starts
LONGEST = 1 << 20
# Where each browser looks for hosts, under HKEY_CURRENT_USER. Opera reads Chrome's.
REGISTRY = {
    "chrome": (r"Software\Google\Chrome",),
    "chromium": (r"Software\Chromium",),
    "edge": (r"Software\Microsoft\Edge",),
    "brave": (r"Software\BraveSoftware\Brave-Browser",),
    "vivaldi": (r"Software\Vivaldi", r"Software\Google\Chrome"),
    "opera": (r"Software\Google\Chrome",),
    "operagx": (r"Software\Google\Chrome",),
    "yandex": (r"Software\Yandex\YandexBrowser",),
}


# --- the messages: four bytes of length, then JSON ---


def read_message(stream) -> dict | None:
    head = stream.read(4)
    if len(head) < 4:
        return None
    size = struct.unpack("<I", head)[0]
    if size > LONGEST:
        raise ValueError("message too long")
    message = json.loads(stream.read(size).decode("utf-8"))
    if not isinstance(message, dict):
        raise ValueError("not a message")
    return message


def write_message(stream, message: dict) -> None:
    data = json.dumps(message).encode("utf-8")
    stream.write(struct.pack("<I", len(data)) + data)
    stream.flush()


# --- what the host does ---


def allowed(url) -> bool:
    if not isinstance(url, str) or len(url) > 2000:
        return False
    try:
        parts = urlsplit(url)
    except ValueError:
        return False
    return parts.scheme == "https" and parts.hostname in SITES and not parts.username and not parts.password


def launch_command(url: str, home: Path = HOME) -> list[str]:
    """The app's own command line, as it last noted it, plus the page to open."""
    info = json.loads((home / LAUNCH).read_text(encoding="utf-8"))
    exe = Path(info["exe"])
    if not exe.is_file() or exe.suffix.lower() != ".exe":
        raise FileNotFoundError(f"Drowse is not at {exe}")
    return [str(exe), *[str(a) for a in info.get("args", [])], f"--open={url}"]


def launch(command: list[str]) -> None:
    """Start the app on its own, so it outlives this host and the browser that started it."""
    flags = subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP
    quiet = {"stdin": subprocess.DEVNULL, "stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL, "close_fds": True}
    try:
        subprocess.Popen(command, creationflags=flags | subprocess.CREATE_BREAKAWAY_FROM_JOB, **quiet)
    except OSError:
        subprocess.Popen(command, creationflags=flags, **quiet)  # the browser's job doesn't allow leaving it


def handle(message: dict, home: Path = HOME, start=launch) -> dict:
    if message.get("ping"):
        return {"ok": True}
    url = message.get("open")
    if not allowed(url):
        return {"ok": False, "error": "Only Netflix and YouTube pages open in Drowse"}
    try:
        start(launch_command(url, home))
    except (OSError, ValueError, KeyError, TypeError) as error:
        return {"ok": False, "error": f"Drowse didn't start: {error}"}
    return {"ok": True}


def main(argv: list[str] | None = None, stdin=None, stdout=None, home: Path = HOME, start=launch) -> int:
    argv = sys.argv[1:] if argv is None else argv
    stdin, stdout = stdin or sys.stdin.buffer, stdout or sys.stdout.buffer
    if not argv or argv[0] != ORIGIN:
        write_message(stdout, {"ok": False, "error": "only the Drowse extension may ask"})
        return 1
    try:
        message = read_message(stdin)
    except (ValueError, UnicodeDecodeError) as error:
        write_message(stdout, {"ok": False, "error": str(error)})
        return 1
    if message is not None:
        write_message(stdout, handle(message, home, start))
    return 0


# --- telling the browsers where the host is ---


def host_files(root: Path, python: Path, home: Path = HOME) -> dict[Path, str]:
    """The small script browsers start, and the manifest that points them to it."""
    folder = home / "native"
    script = folder / "drowse-host.cmd"
    manifest = {
        "name": NAME, "description": "Opens Netflix and YouTube in the Drowse app", "path": str(script),
        "type": "stdio", "allowed_origins": [ORIGIN],
    }  # fmt: skip
    return {
        script: f'@echo off\r\ncd /d "{root}"\r\n"{python}" -m drowse.native %*\r\n',
        folder / f"{NAME}.json": json.dumps(manifest, indent=2) + "\n",
    }


def registry_keys(installed: list[str]) -> list[str]:
    keys = []
    for browser in installed:
        for base in REGISTRY.get(browser, ()):
            key = rf"{base}\NativeMessagingHosts\{NAME}"
            if key not in keys:
                keys.append(key)
    return keys


def register(home: Path = HOME) -> None:
    """Point the installed browsers at the host. Cheap when nothing changed."""
    import winreg

    from . import browsers

    root = Path(__file__).resolve().parent.parent
    python = Path(sys.executable).with_name("python.exe")  # stdio needs the console one; browsers start it hidden
    files = host_files(root, python, home)
    for path, text in files.items():
        if not path.is_file() or path.read_text(encoding="utf-8") != text:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8", newline="")
    manifest = str(home / "native" / f"{NAME}.json")
    for key in registry_keys([b["id"] for b in browsers.find() if b["supported"]]):
        try:
            with winreg.CreateKey(winreg.HKEY_CURRENT_USER, key) as handle:
                try:
                    if winreg.QueryValue(handle, None) == manifest:
                        continue
                except OSError:
                    pass
                winreg.SetValue(handle, "", winreg.REG_SZ, manifest)
        except OSError:
            log.warning("could not register the browser host at %s", key)


def unregister(home: Path = HOME) -> None:
    import winreg

    for key in registry_keys(list(REGISTRY)):
        try:
            winreg.DeleteKey(winreg.HKEY_CURRENT_USER, key)
        except OSError:
            pass
    for path in host_files(Path("."), Path("python.exe"), home):
        path.unlink(missing_ok=True)


def should_register(home: Path = HOME) -> bool:
    """Only for the real install: tests and trial runs use a folder of their own, and leave the browsers alone."""
    default = Path(os.environ.get("LOCALAPPDATA", ".")) / "Drowse"
    return not os.environ.get("DROWSE_TEST") and home.resolve() == default.resolve()


if __name__ == "__main__":
    sys.exit(main())
