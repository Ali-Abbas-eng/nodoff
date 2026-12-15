"""Whether Nodoff starts with Windows: a shortcut in the Startup folder, and nothing else."""

import os
import shutil
from pathlib import Path

_PROGRAMS = Path(os.environ.get("APPDATA", ".")) / "Microsoft" / "Windows" / "Start Menu" / "Programs"
MENU = _PROGRAMS / "Nodoff.lnk"
STARTUP = _PROGRAMS / "Startup" / "Nodoff.lnk"


def enabled() -> bool:
    return STARTUP.exists()


def enable() -> None:
    shutil.copyfile(MENU, STARTUP)


def disable() -> None:
    STARTUP.unlink(missing_ok=True)
