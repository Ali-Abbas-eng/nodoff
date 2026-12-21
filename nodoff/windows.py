"""The parts of Windows that Nodoff needs."""

import ctypes
import logging
import os
import re
import subprocess
import time
from ctypes import wintypes
from pathlib import Path

log = logging.getLogger(__name__)

user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

BROWSERS = {"vivaldi.exe", "chrome.exe", "msedge.exe", "brave.exe", "opera.exe"}

user32.GetWindowLongPtrW.restype = ctypes.c_ssize_t
user32.GetWindowLongPtrW.argtypes = [wintypes.HWND, ctypes.c_int]
user32.SetWindowLongPtrW.restype = ctypes.c_ssize_t
user32.SetWindowLongPtrW.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_ssize_t]
user32.GetParent.restype = wintypes.HWND
user32.GetParent.argtypes = [wintypes.HWND]
user32.SetWindowPos.argtypes = [wintypes.HWND, wintypes.HWND] + [ctypes.c_int] * 4 + [wintypes.UINT]
user32.MonitorFromWindow.restype = wintypes.HMONITOR
user32.MonitorFromWindow.argtypes = [wintypes.HWND, wintypes.DWORD]
user32.GetAsyncKeyState.restype = ctypes.c_short
kernel32.OpenProcess.restype = wintypes.HANDLE
kernel32.CreateMutexW.restype = wintypes.HANDLE
kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
kernel32.QueryFullProcessImageNameW.argtypes = [
    wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD),
]  # fmt: skip


class MONITORINFO(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD), ("rcMonitor", wintypes.RECT),
        ("rcWork", wintypes.RECT), ("dwFlags", wintypes.DWORD),
    ]  # fmt: skip


user32.GetMonitorInfoW.argtypes = [wintypes.HMONITOR, ctypes.POINTER(MONITORINFO)]


class LASTINPUTINFO(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.UINT), ("dwTime", wintypes.DWORD)]


def use_real_pixels() -> None:
    user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))


_mutex = None


def only_instance() -> bool:
    global _mutex
    _mutex = kernel32.CreateMutexW(None, False, f"Nodoff-{os.environ.get('NODOFF_PORT', '')}")
    return ctypes.get_last_error() != 183  # ERROR_ALREADY_EXISTS


def raise_window(title: str) -> bool:
    """Bring a window to the front, found by a pattern for its whole title."""
    found = []

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def look(window, _):
        text = ctypes.create_unicode_buffer(200)
        user32.GetWindowTextW(wintypes.HWND(window), text, 200)
        if user32.IsWindowVisible(wintypes.HWND(window)) and re.fullmatch(title, text.value):
            kind = ctypes.create_unicode_buffer(50)
            user32.GetClassNameW(wintypes.HWND(window), kind, 50)
            if kind.value.startswith("Chrome_WidgetWin"):  # a browser's, not some folder called Nodoff
                found.append(window)
                return False
        return True

    user32.EnumWindows(look, 0)
    if not found:
        return False
    window = wintypes.HWND(found[0])
    if user32.IsIconic(window):
        user32.ShowWindow(window, 9)  # restore
    user32.SetForegroundWindow(window)
    return True


def let_others_come_forward() -> None:
    """Only the program the user just started may do this; it passes the right on."""
    user32.AllowSetForegroundWindow(wintypes.DWORD(0xFFFFFFFF))


def stay_on(on: bool) -> None:
    """Stop Windows from going to sleep in the middle of a session."""
    kernel32.SetThreadExecutionState(0x80000000 | (0x1 if on else 0))


def shut_down() -> None:
    """Turn the PC off, closing every program even if it has unsaved work."""
    if os.environ.get("NODOFF_NO_SHUTDOWN"):
        log.warning("shutdown skipped: NODOFF_NO_SHUTDOWN is set")
        return
    tool = str(Path(os.environ["SystemRoot"]) / "System32" / "shutdown.exe")
    for arguments in (["/s", "/f", "/t", "0"], ["/p", "/f"]):
        result = subprocess.run(
            [tool, *arguments], capture_output=True, text=True, creationflags=subprocess.CREATE_NO_WINDOW
        )
        if result.returncode == 0:
            return
        log.error("shutdown %s failed: %s", arguments, result.stderr.strip())


class InputWatcher:
    """Notices real use of the mouse or keyboard. It learns that a key was pressed, not which."""

    JITTER = 12  # pixels; a mouse on a mattress drifts

    def __init__(self):
        self.last_input = self._last_input_time()
        self.anchor = self._cursor()
        self._keys()

    @staticmethod
    def _last_input_time() -> int:
        info = LASTINPUTINFO(ctypes.sizeof(LASTINPUTINFO), 0)
        user32.GetLastInputInfo(ctypes.byref(info))
        return info.dwTime

    @staticmethod
    def _cursor() -> tuple[int, int]:
        point = wintypes.POINT()
        user32.GetCursorPos(ctypes.byref(point))
        return point.x, point.y

    @staticmethod
    def _keys() -> bool:
        pressed = False
        for key in range(1, 255):  # read them all: each read also resets that key
            pressed |= bool(user32.GetAsyncKeyState(key))
        return pressed

    def used(self) -> bool:
        keys = self._keys()
        latest = self._last_input_time()
        if latest == self.last_input:
            return False
        quiet_for = (latest - self.last_input) & 0xFFFFFFFF
        self.last_input = latest
        x, y = self._cursor()
        if quiet_for > 2000:
            # Judge each burst of movement on its own, so slow drift never adds up.
            previous, self.anchor = self.anchor, (x, y)
        else:
            previous = self.anchor
        moved = abs(x - previous[0]) + abs(y - previous[1]) > self.JITTER
        if moved:
            self.anchor = (x, y)
        return keys or moved


def _process_name(window) -> str:
    pid = wintypes.DWORD()
    user32.GetWindowThreadProcessId(window, ctypes.byref(pid))
    process = kernel32.OpenProcess(0x1000, False, pid)
    if not process:
        return ""
    try:
        path, size = ctypes.create_unicode_buffer(1024), wintypes.DWORD(1024)
        kernel32.QueryFullProcessImageNameW(process, 0, path, ctypes.byref(size))
        return Path(path.value).name.lower()
    finally:
        kernel32.CloseHandle(process)


def netflix_window():
    """The browser window showing Netflix, or failing that any open browser window."""
    best, fallback = None, None

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def visit(window, _):
        nonlocal best, fallback
        if user32.IsWindowVisible(window) and not user32.IsIconic(window):
            title = ctypes.create_unicode_buffer(512)
            user32.GetWindowTextW(window, title, 512)
            if title.value and _process_name(window) in BROWSERS:
                fallback = fallback or window
                if "netflix" in title.value.lower():
                    best = window
                    return False
        return True

    user32.EnumWindows(visit, 0)
    return best or fallback


def monitor_area(window=None) -> tuple[int, int, int, int]:
    """x, y, width, height in real pixels; the main screen if window is None."""
    info = MONITORINFO(cbSize=ctypes.sizeof(MONITORINFO))
    user32.GetMonitorInfoW(user32.MonitorFromWindow(window, 2 if window else 1), ctypes.byref(info))
    r = info.rcMonitor
    return r.left, r.top, r.right - r.left, r.bottom - r.top


def make_ghost(tk_window_id: int) -> int:
    """Let clicks fall through the window, and never let it take focus from the video."""
    handle = user32.GetParent(tk_window_id) or tk_window_id
    layered, transparent, no_activate, tool = 0x80000, 0x20, 0x8000000, 0x80
    style = user32.GetWindowLongPtrW(handle, -20)
    user32.SetWindowLongPtrW(handle, -20, style | layered | transparent | no_activate | tool)
    return handle


def keep_on_top(handle: int) -> None:
    user32.SetWindowPos(handle, wintypes.HWND(-1), 0, 0, 0, 0, 0x1 | 0x2 | 0x10)  # no size, move, focus


if __name__ == "__main__":  # try the input watcher by hand
    watcher = InputWatcher()
    while True:
        time.sleep(0.1)
        print(watcher.used(), end=" ", flush=True)
