import tkinter as tk
from typing import Callable, Optional, Union

from ui.theme import ACCENT, BG2, FG, SURFACE


class Tooltip:
    """Lightweight dark-themed hover tooltip supporting static or dynamic text."""

    def __init__(self, widget: tk.Widget, text: Union[str, Callable[[], str]], delay_ms: int = 450):
        self._widget = widget
        self._text = text
        self._delay_ms = delay_ms
        self._after_id: Optional[str] = None
        self._tip_win: Optional[tk.Toplevel] = None

        widget.bind("<Enter>", self._schedule, add="+")
        widget.bind("<Leave>", self._hide, add="+")
        widget.bind("<ButtonPress>", self._hide, add="+")

    def _schedule(self, _event=None) -> None:
        self._cancel()
        self._after_id = self._widget.after(self._delay_ms, self._show)

    def _cancel(self) -> None:
        if self._after_id:
            try:
                self._widget.after_cancel(self._after_id)
            except tk.TclError:
                pass
            self._after_id = None

    def _show(self) -> None:
        self._after_id = None
        content = self._text() if callable(self._text) else self._text
        if not content:
            return
        try:
            x = self._widget.winfo_rootx() + 12
            y = self._widget.winfo_rooty() + self._widget.winfo_height() + 6
        except tk.TclError:
            return

        win = tk.Toplevel(self._widget)
        win.wm_overrideredirect(True)
        win.wm_geometry(f"+{x}+{y}")
        win.configure(bg=ACCENT)

        frame = tk.Frame(win, bg=SURFACE, padx=8, pady=4)
        frame.pack(padx=1, pady=1)
        tk.Label(
            frame,
            text=content,
            bg=SURFACE,
            fg=FG,
            font=("Segoe UI", 9),
            justify="left",
            wraplength=520,
        ).pack()
        self._tip_win = win

    def _hide(self, _event=None) -> None:
        self._cancel()
        if self._tip_win:
            try:
                self._tip_win.destroy()
            except tk.TclError:
                pass
            self._tip_win = None
