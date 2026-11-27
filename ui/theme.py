from tkinter import ttk

# Catppuccin Mocha palette
BG       = "#1e1e2e"
BG2      = "#2a2a3e"
SURFACE  = "#313244"
ACCENT   = "#7c6af7"
ACCENT2  = "#5a4fcf"
FG       = "#cdd6f4"
FG_DIM   = "#6c7086"
GREEN    = "#a6e3a1"
YELLOW   = "#f9e2af"
RED      = "#f38ba8"
RED_DARK = "#c94c6e"
BLUE     = "#89b4fa"
ROW_ODD  = "#252535"
ROW_EVEN = "#1e1e2e"


def apply_theme(root) -> ttk.Style:
    style = ttk.Style(root)
    style.theme_use("clam")
    style.configure(".", background=BG, foreground=FG, font=("Segoe UI", 10))
    style.configure(
        "Treeview",
        background=BG2,
        foreground=FG,
        fieldbackground=BG2,
        rowheight=32,
        borderwidth=0,
        font=("Segoe UI", 10),
    )
    style.configure(
        "Treeview.Heading",
        background=BG2,
        foreground=ACCENT,
        relief="flat",
        font=("Segoe UI", 10, "bold"),
    )
    style.map(
        "Treeview",
        background=[("selected", ACCENT2)],
        foreground=[("selected", FG)],
    )
    style.configure(
        "App.TButton",
        background=BG2,
        foreground=FG,
        borderwidth=1,
        relief="flat",
        padding=(12, 6),
        font=("Segoe UI", 10),
    )
    style.map(
        "App.TButton",
        background=[("active", ACCENT2), ("disabled", BG)],
        foreground=[("active", FG), ("disabled", FG_DIM)],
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
        foreground=[("active", FG), ("disabled", FG_DIM)],
    )
    style.configure(
        "Convert.TButton",
        background=ACCENT,
        foreground="#ffffff",
        borderwidth=0,
        relief="flat",
        padding=(20, 8),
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
        padding=(20, 8),
        font=("Segoe UI", 10, "bold"),
    )
    style.map(
        "Stop.TButton",
        background=[("active", RED), ("disabled", BG2)],
        foreground=[("active", "#1e1e2e"), ("disabled", FG_DIM)],
    )
    style.configure(
        "Green.Horizontal.TProgressbar",
        troughcolor=BG2,
        background=GREEN,
        bordercolor=BG,
        lightcolor=GREEN,
        darkcolor=GREEN,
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
