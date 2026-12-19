"""Finds the browsers on this PC and whether Nodoff's extension is in them.

Chrome-based browsers will not let another program add an extension that is not in their
store, so Nodoff opens the right page and the user clicks "Load unpacked" once. Whether
that worked is read from each browser profile's own settings files.
"""

import json
import os
import subprocess
import winreg
from dataclasses import dataclass
from pathlib import Path

EXTENSION_ID = "cmdgmfhaelhemglikmcnanddiblekkoc"
EXTENSION_FOLDER = Path(__file__).parent.parent / "extension"

_LOCAL = os.environ.get("LOCALAPPDATA", "")
_ROAMING = os.environ.get("APPDATA", "")
_PROGRAMS = [os.environ.get(k, "") for k in ("ProgramFiles", "ProgramFiles(x86)")]


@dataclass(frozen=True)
class Kind:
    id: str
    name: str
    exe: str  # file name of the program
    places: tuple[str, ...]  # where the program usually is, relative to these roots
    data: str  # the user data folder
    page: str  # the extensions page
    steps: tuple[str, ...]
    single_profile: bool = False  # Opera keeps one profile in the data folder itself
    supported: bool = True


CHROME_STEPS = (
    "Turn on Developer mode, at the top right",
    "Click Load unpacked",
    "Paste the folder and press Select Folder",
)
KINDS = [
    Kind("vivaldi", "Vivaldi", "vivaldi.exe", ("Vivaldi/Application",), f"{_LOCAL}/Vivaldi/User Data", "vivaldi://extensions", CHROME_STEPS),
    Kind("chrome", "Google Chrome", "chrome.exe", ("Google/Chrome/Application",), f"{_LOCAL}/Google/Chrome/User Data", "chrome://extensions", CHROME_STEPS),
    Kind("edge", "Microsoft Edge", "msedge.exe", ("Microsoft/Edge/Application",), f"{_LOCAL}/Microsoft/Edge/User Data", "edge://extensions", (
        "Turn on Developer mode, in the list on the left",
        "Click Load unpacked",
        "Paste the folder and press Select Folder",
    )),
    Kind("brave", "Brave", "brave.exe", ("BraveSoftware/Brave-Browser/Application",), f"{_LOCAL}/BraveSoftware/Brave-Browser/User Data", "brave://extensions", CHROME_STEPS),
    Kind("opera", "Opera", "opera.exe", ("Programs/Opera",), f"{_ROAMING}/Opera Software/Opera Stable", "opera://extensions", CHROME_STEPS, single_profile=True),
    Kind("operagx", "Opera GX", "opera.exe", ("Programs/Opera GX",), f"{_ROAMING}/Opera Software/Opera GX Stable", "opera://extensions", CHROME_STEPS, single_profile=True),
    Kind("chromium", "Chromium", "chrome.exe", ("Chromium/Application",), f"{_LOCAL}/Chromium/User Data", "chrome://extensions", CHROME_STEPS),
    Kind("yandex", "Yandex Browser", "browser.exe", ("Yandex/YandexBrowser/Application",), f"{_LOCAL}/Yandex/YandexBrowser/User Data", "browser://extensions", CHROME_STEPS),
    Kind("firefox", "Firefox", "firefox.exe", ("Mozilla Firefox",), "", "", (), supported=False),
]  # fmt: skip


def _registered() -> dict[str, str]:
    """Browsers Windows knows about: file name -> full path."""
    found = {}
    for root in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
        for base in (r"SOFTWARE\Clients\StartMenuInternet", r"SOFTWARE\WOW6432Node\Clients\StartMenuInternet"):
            try:
                key = winreg.OpenKey(root, base)
            except OSError:
                continue
            with key:
                for i in range(winreg.QueryInfoKey(key)[0]):
                    try:
                        command = winreg.QueryValue(key, winreg.EnumKey(key, i) + r"\shell\open\command")
                    except OSError:
                        continue
                    path = command.strip().split('"')[1] if command.startswith('"') else command.split()[0]
                    found.setdefault(Path(path).name.lower(), path)
    return found


def _program(kind: Kind, registered: dict[str, str]) -> str | None:
    for root in [_LOCAL, *_PROGRAMS]:
        for place in kind.places:
            path = Path(root) / place / kind.exe
            if root and path.is_file():
                return str(path)
    path = registered.get(kind.exe)
    # Chrome and Chromium share a file name, so only trust the registry for the right one.
    if path and Path(path).is_file() and all(p.lower() in path.lower() for p in kind.places[0].split("/")[:1]):
        return path
    return None


def _read(path: Path) -> dict:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def profiles(kind: Kind) -> list[dict]:
    """Each profile, with whether the extension is in it and turned on."""
    data = Path(kind.data)
    if not kind.data or not data.is_dir():
        return []
    if kind.single_profile:
        folders = [(data, "Default")]
    else:
        names = _read(data / "Local State").get("profile", {}).get("info_cache", {})
        folders = [
            (folder, names.get(folder.name, {}).get("name", folder.name))
            for folder in sorted(data.iterdir())
            if folder.is_dir() and (folder.name == "Default" or folder.name.startswith("Profile "))
        ]
    result = []
    for folder, name in folders:
        settings = {}
        for file in ("Secure Preferences", "Preferences"):
            settings.update(_read(folder / file).get("extensions", {}).get("settings", {}).get(EXTENSION_ID, {}))
        if not (folder / "Preferences").exists():
            continue
        state = "missing"
        if settings and settings.get("path"):
            state = "off" if settings.get("disable_reasons") or settings.get("state") == 0 else "on"
        result.append({"name": name, "state": state})
    return result


def find() -> list[dict]:
    registered = _registered()
    found = []
    for kind in KINDS:
        program = _program(kind, registered)
        if not program:
            continue
        found.append({
            "id": kind.id, "name": kind.name, "supported": kind.supported, "steps": list(kind.steps),
            "page": kind.page, "profiles": profiles(kind) if kind.supported else [],
        })  # fmt: skip
    return found


def open_extensions_page(kind_id: str) -> None:
    kind = next(k for k in KINDS if k.id == kind_id and k.supported)
    program = _program(kind, _registered())
    if not program:
        raise ValueError(f"{kind.name} is not installed")
    subprocess.Popen([program, kind.page], creationflags=subprocess.DETACHED_PROCESS)


def app_window(url: str) -> bool:
    """Show a page as a plain window, with no tabs or address bar."""
    registered = _registered()
    for kind_id in ("edge", "chrome", "brave", "vivaldi", "chromium"):
        program = _program(next(k for k in KINDS if k.id == kind_id), registered)
        if program:
            subprocess.Popen(
                [program, f"--app={url}", "--window-size=1180,820"],
                creationflags=subprocess.DETACHED_PROCESS,
            )
            return True
    return False
