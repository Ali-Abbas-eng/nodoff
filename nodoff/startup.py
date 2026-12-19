"""Whether Nodoff starts with Windows: a shortcut in the Startup folder, and nothing else."""

import os
import subprocess
import sys
from pathlib import Path

_PROGRAMS = Path(os.environ.get("APPDATA", ".")) / "Microsoft" / "Windows" / "Start Menu" / "Programs"
STARTUP = _PROGRAMS / "Startup" / "Nodoff.lnk"


def enabled() -> bool:
    return STARTUP.exists()


def enable() -> None:
    target = Path(sys.executable).with_name("pythonw.exe")
    script = (
        "$l=(New-Object -ComObject WScript.Shell).CreateShortcut($env:NODOFF_LINK);"
        "$l.TargetPath=$env:NODOFF_TARGET;$l.Arguments='-m nodoff --quiet';"
        "$l.WorkingDirectory=$env:NODOFF_DIR;$l.Description='Asks if you are still watching';$l.Save()"
    )
    env = {**os.environ, "NODOFF_LINK": str(STARTUP), "NODOFF_TARGET": str(target),
           "NODOFF_DIR": str(Path(__file__).parent.parent)}  # fmt: skip
    subprocess.run(["powershell", "-NoProfile", "-Command", script], env=env, check=True,
                   creationflags=subprocess.CREATE_NO_WINDOW)  # fmt: skip


def disable() -> None:
    STARTUP.unlink(missing_ok=True)
