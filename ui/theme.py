import ctypes
import os
import sys
from tkinter import ttk

# Catppuccin Mocha palette
BG       = "#1e1e2e"
BG2      = "#2a2a3e"
SURFACE  = "#313244"
OVERLAY  = "#45475a"
ACCENT   = "#7c6af7"
ACCENT2  = "#5a4fcf"
FG       = "#cdd6f4"
FG_DIM   = "#7f849c"
GREEN    = "#a6e3a1"
YELLOW   = "#f9e2af"
RED      = "#f38ba8"
RED_DARK = "#c94c6e"
BLUE     = "#89b4fa"
ROW_ODD  = "#252535"
ROW_EVEN = "#1e1e2e"


def enable_high_dpi() -> None:
    """Enable crisp Windows DPI awareness before creating Tk root."""
    if os.name != "nt":
        return
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except Exception:
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass


def get_asset_path(filename: str) -> str:
    """Locate bundled asset in PyInstaller _MEIPASS or source tree."""
    base = getattr(sys, "_MEIPASS", None)
    if not base:
        base = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(base, "assets", filename)


def apply_theme(root) -> ttk.Style:
    # Dark dropdown listbox for ttk.Combobox
    root.option_add("*TCombobox*Listbox.background", BG2)
    root.option_add("*TCombobox*Listbox.foreground", FG)
    root.option_add("*TCombobox*Listbox.selectBackground", ACCENT)
    root.option_add("*TCombobox*Listbox.selectForeground", "#ffffff")
    root.option_add("*TCombobox*Listbox.font", ("Segoe UI", 9))

    style = ttk.Style(root)
    style.theme_use("clam")
    style.configure(".", background=BG, foreground=FG, font=("Segoe UI", 10))

    style.configure(
        "TCombobox",
        fieldbackground=SURFACE,
        background=SURFACE,
        foreground=FG,
        arrowcolor=FG,
        bordercolor=OVERLAY,
        lightcolor=SURFACE,
        darkcolor=SURFACE,
        padding=(6, 3),
    )
    style.map(
        "TCombobox",
        fieldbackground=[("readonly", SURFACE), ("disabled", BG)],
        background=[("readonly", SURFACE), ("active", OVERLAY), ("disabled", BG)],
        foreground=[("readonly", FG), ("disabled", FG_DIM)],
        arrowcolor=[("disabled", FG_DIM)],
    )

    style.configure(
        "Treeview",
        background=BG2,
        foreground=FG,
        fieldbackground=BG2,
        rowheight=30,
        borderwidth=0,
        font=("Segoe UI", 9),
    )
    style.configure(
        "Treeview.Heading",
        background=SURFACE,
        foreground=ACCENT,
        relief="flat",
        padding=(6, 6),
        font=("Segoe UI", 9, "bold"),
    )
    style.map(
        "Treeview.Heading",
        background=[("active", OVERLAY)],
    )
    style.map(
        "Treeview",
        background=[("selected", ACCENT2)],
        foreground=[("selected", "#ffffff")],
    )

    style.configure(
        "Vertical.TScrollbar",
        background=SURFACE,
        troughcolor=BG,
        bordercolor=BG,
        arrowcolor=FG_DIM,
        lightcolor=SURFACE,
        darkcolor=SURFACE,
    )
    style.map(
        "Vertical.TScrollbar",
        background=[("active", OVERLAY)],
    )

    style.configure(
        "App.TButton",
        background=SURFACE,
        foreground=FG,
        borderwidth=0,
        relief="flat",
        padding=(12, 6),
        font=("Segoe UI", 9, "bold"),
    )
    style.map(
        "App.TButton",
        background=[("active", ACCENT2), ("disabled", BG)],
        foreground=[("active", "#ffffff"), ("disabled", FG_DIM)],
    )
    style.configure(
        "Small.TButton",
        background=SURFACE,
        foreground=FG,
        borderwidth=0,
        relief="flat",
        padding=(10, 3),
        font=("Segoe UI", 9),
    )
    style.map(
        "Small.TButton",
        background=[("active", ACCENT2), ("disabled", BG2)],
        foreground=[("active", "#ffffff"), ("disabled", FG_DIM)],
    )
    style.configure(
        "Convert.TButton",
        background=ACCENT,
        foreground="#ffffff",
        borderwidth=0,
        relief="flat",
        padding=(20, 7),
        font=("Segoe UI", 10, "bold"),
    )
    style.map(
        "Convert.TButton",
        background=[("active", ACCENT2), ("disabled", BG2)],
        foreground=[("active", "#ffffff"), ("disabled", FG_DIM)],
    )
    style.configure(
        "Stop.TButton",
        background=RED_DARK,
        foreground="#ffffff",
        borderwidth=0,
        relief="flat",
        padding=(20, 7),
        font=("Segoe UI", 10, "bold"),
    )
    style.map(
        "Stop.TButton",
        background=[("active", RED), ("disabled", BG2)],
        foreground=[("active", BG), ("disabled", FG_DIM)],
    )
    style.configure(
        "Green.Horizontal.TProgressbar",
        troughcolor=BG2,
        background=GREEN,
        bordercolor=BG,
        lightcolor=GREEN,
        darkcolor=GREEN,
        thickness=6,
    )
    style.configure(
        "App.TCheckbutton",
        background=BG2,
        foreground=FG,
        font=("Segoe UI", 9),
    )
    style.map(
        "App.TCheckbutton",
        background=[("active", BG2)],
        foreground=[("disabled", FG_DIM)],
    )
    return style
