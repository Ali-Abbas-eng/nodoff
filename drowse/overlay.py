"""The strip along the bottom of the screen."""

import tkinter as tk
from tkinter import font

from . import windows

BACK, TRACK, AMBER, SOFT = "#120d07", "#2a1e10", "#c98a45", "#8a6335"


class Overlay:
    def __init__(self, root: tk.Tk):
        self.root = root
        self.window: tk.Toplevel | None = None
        self.handle = 0
        self.text = ("", "")

    def show(self, title: str, hint: str, progress: float | None) -> None:
        if self.window is None:
            self._open()
        if (title, hint) != self.text:
            self.text = (title, hint)
            self.canvas.itemconfig(self.title, text=title)
            self.canvas.itemconfig(self.hint, text=hint)
            gap = round(self.height * 0.35)
            widths = [self.canvas.bbox(i) for i in (self.title, self.hint)]
            total = sum(b[2] - b[0] for b in widths if b) + gap
            left = (self.width - total) // 2
            middle = (self.height - self.bar) // 2
            self.canvas.coords(self.title, left, middle)
            self.canvas.coords(self.hint, left + widths[0][2] - widths[0][0] + gap, middle)
        edge = round(self.width * (progress or 0))
        self.canvas.coords(self.fill, 0, self.height - self.bar, edge, self.height)
        windows.keep_on_top(self.handle)

    def hide(self) -> None:
        if self.window:
            self.window.destroy()
            self.window = None
            self.text = ("", "")

    def _open(self) -> None:
        x, y, self.width, screen = windows.monitor_area(windows.netflix_window())
        self.height = max(44, round(screen * 0.055))
        self.bar = max(6, round(screen * 0.008))
        self.window = window = tk.Toplevel(self.root)
        window.overrideredirect(True)
        window.attributes("-alpha", 0.0)
        window.geometry(f"{self.width}x{self.height}+{x}+{y + screen - self.height}")
        self.canvas = canvas = tk.Canvas(window, bg=BACK, highlightthickness=0)
        canvas.pack(fill="both", expand=True)
        size = -round(self.height * 0.38)  # negative means pixels
        self.title = canvas.create_text(0, 0, anchor="w", fill=AMBER, font=font.Font(family="Segoe UI Semibold", size=size))
        self.hint = canvas.create_text(0, 0, anchor="w", fill=SOFT, font=font.Font(family="Segoe UI", size=round(size * 0.8)))
        canvas.create_rectangle(0, self.height - self.bar, self.width, self.height, fill=TRACK, width=0)
        self.fill = canvas.create_rectangle(0, 0, 0, 0, fill=AMBER, width=0)
        window.update_idletasks()
        self.handle = windows.make_ghost(window.winfo_id())
        window.attributes("-alpha", 0.9)
