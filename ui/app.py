import os
import queue
import subprocess
import threading
import tkinter as tk
from tkinter import filedialog, messagebox, ttk
from typing import Optional

from core.config import AppConfig, load_config, save_config
from core.engine import ConversionEngine, default_worker_count, format_eta
from core.ffmpeg_manager import download_ffmpeg, find_ffmpeg, find_ffprobe
from core.models import (
    APP_VERSION,
    AUDIO_EXTENSIONS,
    BITRATE_PRESETS,
    CONFLICT_POLICIES,
    OUTPUT_FORMATS,
    SAMPLE_RATE_PRESETS,
    AudioItem,
    ConversionSettings,
    FileStatus,
    format_bytes,
    resolve_output_params,
)
from core.probe import collect_dropped_paths, make_audio_item, probe_files_parallel, scan_audio_files
from ui.dnd import WinFileDropHandler
from ui.theme import (
    ACCENT,
    BG,
    BG2,
    BLUE,
    FG,
    FG_DIM,
    GREEN,
    OVERLAY,
    RED,
    ROW_EVEN,
    ROW_ODD,
    SURFACE,
    YELLOW,
    apply_theme,
    enable_high_dpi,
    get_asset_path,
)
from ui.widgets import Tooltip

THREAD_CHOICES = ["Auto", "1", "2", "4", "6", "8"]

CHECK_ON = "\u2611"   # ☑
CHECK_OFF = "\u2610"  # ☐

COLUMNS = (
    ("chk",        CHECK_ON,        34,  False, "center"),
    ("name",       "File name",     290, True,  "w"),
    ("format",     "Format",        64,  False, "center"),
    ("duration",   "Duration",      74,  False, "center"),
    ("size",       "Size",          122, False, "center"),
    ("bitrate",    "Bitrate",       82,  False, "center"),
    ("samplerate", "Sample Rate",   88,  False, "center"),
    ("tofmt",      "To Format",     78,  False, "center"),
    ("tobr",       "To Bitrate",    82,  False, "center"),
    ("tosr",       "To Sample Rate", 96, False, "center"),
    ("status",     "Status",        88,  False, "center"),
)


def _label_for_value(pairs: list[tuple[str, str]], value: str) -> str:
    for label, val in pairs:
        if val == value:
            return label
    return pairs[0][0]


def _value_for_label(pairs: list[tuple[str, str]], label: str) -> str:
    for lbl, val in pairs:
        if lbl == label:
            return val
    return pairs[0][1]


def _open_in_explorer(path: str, select_file: bool = False) -> None:
    if not path or not os.path.exists(path):
        return
    try:
        if os.name == "nt":
            if select_file and os.path.isfile(path):
                subprocess.Popen(["explorer", "/select,", os.path.normpath(path)])
            else:
                os.startfile(path)
        else:
            subprocess.Popen(["xdg-open", path])
    except Exception:
        pass


class ConverterApp(tk.Tk):
    def __init__(self, config_path: Optional[str] = None, enable_dnd: bool = True):
        super().__init__()
        self._config_path = config_path
        self._cfg: AppConfig = load_config(config_path)

        self.title("Audio Converter")
        self._apply_icon()
        self._apply_initial_geometry()
        self.minsize(1060, 680)
        self.configure(bg=BG)

        self.source_dir = tk.StringVar(value=self._cfg.source_dir)
        self.output_dir = tk.StringVar(value=self._cfg.output_dir)
        initial_fmt = self._cfg.target_format if self._cfg.target_format in OUTPUT_FORMATS else "mp3"
        self._target_fmt = tk.StringVar(value=initial_fmt)

        saved_threads = str(self._cfg.max_workers) if self._cfg.max_workers > 0 else "Auto"
        if saved_threads not in THREAD_CHOICES:
            saved_threads = "Auto"
        self._threads_var = tk.StringVar(value=saved_threads)

        self._bitrate_var = tk.StringVar(value=_label_for_value(BITRATE_PRESETS, self._cfg.bitrate_mode))
        self._samplerate_var = tk.StringVar(value=_label_for_value(SAMPLE_RATE_PRESETS, self._cfg.sample_rate_mode))
        self._conflict_var = tk.StringVar(value=_label_for_value(CONFLICT_POLICIES, self._cfg.conflict_policy))

        self._subfolders_var = tk.BooleanVar(value=self._cfg.include_subfolders)
        self._keep_tags_var = tk.BooleanVar(value=self._cfg.keep_metadata and self._cfg.keep_cover_art)
        self._loudnorm_var = tk.BooleanVar(value=self._cfg.normalize_loudness)
        self._mono_var = tk.BooleanVar(value=self._cfg.force_mono)
        self._search_var = tk.StringVar(value="")

        self._items: dict[str, AudioItem] = {}
        self._item_order: list[str] = []
        self._sort_col: Optional[str] = None
        self._sort_desc: bool = False
        self._converting = False
        self._ffmpeg_exe: Optional[str] = None
        self._ffprobe_exe: Optional[str] = None

        self._probe_gen = 0
        self._closing = threading.Event()
        self._engine = ConversionEngine()
        self._events: queue.Queue = queue.Queue()
        self._dnd: Optional[WinFileDropHandler] = None

        apply_theme(self)
        self._build_ui()
        self._bind_shortcuts()
        self.protocol("WM_DELETE_WINDOW", self._on_close)

        if enable_dnd:
            self._dnd = WinFileDropHandler(self, self._on_files_dropped)
            self.after(250, self._dnd.attach)

        self._poll_job = self.after(40, self._poll_events)
        self.after(150, self._startup_init)

    def _apply_icon(self) -> None:
        ico_path = get_asset_path("icon.ico")
        if os.path.isfile(ico_path):
            try:
                self.iconbitmap(default=ico_path)
            except tk.TclError:
                pass

    def _apply_initial_geometry(self) -> None:
        sw = self.winfo_screenwidth()
        sh = self.winfo_screenheight()
        if self._cfg.window_geometry:
            self.geometry(self._cfg.window_geometry)
            return
        win_w = min(1320, max(1060, sw - 80))
        win_h = min(860, max(680, sh - 100))
        self.geometry(f"{win_w}x{win_h}")

    def _build_ui(self) -> None:
        # Row 1: Primary toolbar
        top = tk.Frame(self, bg=BG, pady=10, padx=16)
        top.pack(fill="x")
        top.columnconfigure(2, weight=1)
        top.columnconfigure(4, weight=1)

        self._src_btn = ttk.Button(top, text="Source", style="App.TButton",
                                   command=self._pick_source)
        self._src_btn.grid(row=0, column=0, sticky="w", padx=(0, 6))
        Tooltip(self._src_btn, "Choose source folder with audio files")

        self._add_files_btn = ttk.Button(top, text="+ Files", style="App.TButton",
                                         command=self._add_files_dialog)
        self._add_files_btn.grid(row=0, column=1, sticky="w")
        Tooltip(self._add_files_btn, "Add individual audio files (or Drag & Drop onto window)")

        self._src_lbl = tk.Label(top, textvariable=self.source_dir, bg=BG, fg=FG_DIM,
                                 font=("Segoe UI", 9), anchor="w", padx=8)
        self._src_lbl.grid(row=0, column=2, sticky="ew", padx=(0, 12))
        Tooltip(self._src_lbl, lambda: self.source_dir.get() or "Drop files/folders here or click Source")

        self._out_btn = ttk.Button(top, text="Output", style="App.TButton",
                                   command=self._pick_output)
        self._out_btn.grid(row=0, column=3, sticky="w")
        Tooltip(self._out_btn, "Choose output folder for converted files")

        self._out_lbl = tk.Label(top, textvariable=self.output_dir, bg=BG, fg=BLUE,
                                 font=("Segoe UI", 9), anchor="w", padx=8, cursor="hand2")
        self._out_lbl.grid(row=0, column=4, sticky="ew", padx=(0, 12))
        self._out_lbl.bind("<Button-1>", lambda _e: self._open_output_folder())
        Tooltip(self._out_lbl, lambda: (
            f"Click to open in Explorer:\n{self.output_dir.get()}"
            if self.output_dir.get() else "No output folder selected"
        ))

        self._fmt_combo = ttk.Combobox(
            top,
            textvariable=self._target_fmt,
            values=list(OUTPUT_FORMATS.keys()),
            state="readonly",
            width=7,
            font=("Segoe UI", 10, "bold"),
        )
        self._fmt_combo.grid(row=0, column=5, sticky="e", padx=(0, 12))
        self._fmt_combo.bind("<<ComboboxSelected>>", self._on_settings_changed)
        Tooltip(self._fmt_combo, "Target audio format")

        self._convert_btn = ttk.Button(top, text="Convert", style="Convert.TButton",
                                       command=self._start_conversion)
        self._convert_btn.grid(row=0, column=6, sticky="e")

        self._stop_btn = ttk.Button(top, text="Stop", style="Stop.TButton",
                                    command=self._stop_conversion)

        # Row 2: Audio & batch options bar
        opts = tk.Frame(self, bg=BG2, pady=6, padx=16)
        opts.pack(fill="x")

        tk.Label(opts, text="Bitrate:", bg=BG2, fg=FG_DIM,
                 font=("Segoe UI", 9)).pack(side="left", padx=(0, 4))
        self._br_combo = ttk.Combobox(
            opts,
            textvariable=self._bitrate_var,
            values=[lbl for lbl, _ in BITRATE_PRESETS],
            state="readonly",
            width=8,
            font=("Segoe UI", 9),
        )
        self._br_combo.pack(side="left", padx=(0, 12))
        self._br_combo.bind("<<ComboboxSelected>>", self._on_settings_changed)
        Tooltip(self._br_combo, "Auto preserves original bitrate (clamped to encoder max).\nVBR V0 is top-tier variable bitrate for MP3.")

        tk.Label(opts, text="Rate:", bg=BG2, fg=FG_DIM,
                 font=("Segoe UI", 9)).pack(side="left", padx=(0, 4))
        self._sr_combo = ttk.Combobox(
            opts,
            textvariable=self._samplerate_var,
            values=[lbl for lbl, _ in SAMPLE_RATE_PRESETS],
            state="readonly",
            width=9,
            font=("Segoe UI", 9),
        )
        self._sr_combo.pack(side="left", padx=(0, 12))
        self._sr_combo.bind("<<ComboboxSelected>>", self._on_settings_changed)

        tk.Label(opts, text="If exists:", bg=BG2, fg=FG_DIM,
                 font=("Segoe UI", 9)).pack(side="left", padx=(0, 4))
        self._conflict_combo = ttk.Combobox(
            opts,
            textvariable=self._conflict_var,
            values=[lbl for lbl, _ in CONFLICT_POLICIES],
            state="readonly",
            width=12,
            font=("Segoe UI", 9),
        )
        self._conflict_combo.pack(side="left", padx=(0, 12))

        tk.Label(opts, text="Threads:", bg=BG2, fg=FG_DIM,
                 font=("Segoe UI", 9)).pack(side="left", padx=(0, 4))
        self._threads_combo = ttk.Combobox(
            opts,
            textvariable=self._threads_var,
            values=THREAD_CHOICES,
            state="readonly",
            width=5,
            font=("Segoe UI", 9),
        )
        self._threads_combo.pack(side="left", padx=(0, 14))

        self._subfolders_cb = ttk.Checkbutton(
            opts, text="Subfolders", variable=self._subfolders_var,
            style="App.TCheckbutton", command=self._on_subfolders_toggled,
        )
        self._subfolders_cb.pack(side="left", padx=(0, 10))
        Tooltip(self._subfolders_cb, "Recursively scan subfolders and preserve album folder hierarchy in Output")

        self._tags_cb = ttk.Checkbutton(
            opts, text="Tags & Cover", variable=self._keep_tags_var,
            style="App.TCheckbutton",
        )
        self._tags_cb.pack(side="left", padx=(0, 10))
        Tooltip(self._tags_cb, "Preserve metadata tags and embedded album artwork where supported")

        self._loudnorm_cb = ttk.Checkbutton(
            opts, text="Normalize", variable=self._loudnorm_var,
            style="App.TCheckbutton",
        )
        self._loudnorm_cb.pack(side="left", padx=(0, 10))
        Tooltip(self._loudnorm_cb, "Normalize loudness to -16 LUFS (EBU R128)")

        self._mono_cb = ttk.Checkbutton(
            opts, text="Mono", variable=self._mono_var,
            style="App.TCheckbutton",
        )
        self._mono_cb.pack(side="left")
        Tooltip(self._mono_cb, "Downmix audio to mono (great for audiobooks and podcasts)")

        tk.Frame(self, bg=ACCENT, height=1).pack(fill="x")

        # Row 3: Status, filter search, action pills, and counts
        info_frame = tk.Frame(self, bg=BG2, pady=6, padx=16)
        info_frame.pack(fill="x")

        self._status_var = tk.StringVar(value="Drop audio files/folders here or click Source")
        tk.Label(info_frame, textvariable=self._status_var, bg=BG2, fg=FG_DIM,
                 font=("Segoe UI", 9)).pack(side="left")

        self._count_var = tk.StringVar(value="")
        tk.Label(info_frame, textvariable=self._count_var, bg=BG2, fg=FG,
                 font=("Segoe UI", 9, "bold")).pack(side="right")

        # Filter search box
        search_box = tk.Frame(info_frame, bg=SURFACE, padx=6, pady=2)
        search_box.pack(side="right", padx=(0, 12))
        tk.Label(search_box, text="Filter:", bg=SURFACE, fg=FG_DIM,
                 font=("Segoe UI", 8)).pack(side="left", padx=(0, 4))
        self._search_entry = tk.Entry(
            search_box,
            textvariable=self._search_var,
            bg=SURFACE,
            fg=FG,
            insertbackground=FG,
            relief="flat",
            width=18,
            font=("Segoe UI", 9),
        )
        self._search_entry.pack(side="left")
        self._search_var.trace_add("write", lambda *_: self._rebuild_tree())

        self._open_out_btn = ttk.Button(
            info_frame, text="Open Output", style="Small.TButton",
            command=self._open_output_folder,
        )
        self._retry_btn = ttk.Button(
            info_frame, text="Retry Failed", style="Small.TButton",
            command=self._retry_failed,
        )

        self._prog_var = tk.DoubleVar(value=0)
        ttk.Progressbar(
            self,
            variable=self._prog_var,
            maximum=100,
            mode="determinate",
            style="Green.Horizontal.TProgressbar",
        ).pack(fill="x")

        # Table area
        table_frame = tk.Frame(self, bg=BG)
        table_frame.pack(fill="both", expand=True, padx=16, pady=10)

        col_ids = tuple(c[0] for c in COLUMNS)
        self._tree = ttk.Treeview(
            table_frame, columns=col_ids, show="headings", selectmode="extended"
        )
        for cid, heading, width, stretch, anchor in COLUMNS:
            if cid == "chk":
                self._tree.heading(cid, text=heading, command=self._toggle_select_all)
            else:
                self._tree.heading(cid, text=heading, command=lambda c=cid: self._sort_by(c))
            self._tree.column(cid, width=width, stretch=stretch, anchor=anchor)

        vsb = ttk.Scrollbar(table_frame, orient="vertical", command=self._tree.yview)
        self._tree.configure(yscrollcommand=vsb.set)
        self._tree.pack(side="left", fill="both", expand=True)
        vsb.pack(side="right", fill="y")

        self._tree.tag_configure("odd",       background=ROW_ODD)
        self._tree.tag_configure("even",      background=ROW_EVEN)
        self._tree.tag_configure("unchecked", foreground=FG_DIM)
        self._tree.tag_configure("queued",    foreground=BLUE)
        self._tree.tag_configure("progress",  foreground=YELLOW)
        self._tree.tag_configure("done",      foreground=GREEN)
        self._tree.tag_configure("skipped",   foreground=FG_DIM)
        self._tree.tag_configure("cancelled", foreground=FG_DIM)
        self._tree.tag_configure("error",     foreground=RED)

        self._tree.bind("<Button-1>", self._on_tree_click)
        self._tree.bind("<Double-1>", self._on_row_double_click)
        self._tree.bind("<Button-3>", self._on_right_click)

        # Context menu
        self._ctx_menu = tk.Menu(
            self, tearoff=0, bg=SURFACE, fg=FG,
            activebackground=ACCENT, activeforeground="#ffffff",
            font=("Segoe UI", 9),
        )

        # Bottom bar
        bottom_bar = tk.Frame(self, bg=BG)
        bottom_bar.pack(side="bottom", fill="x", pady=(0, 6), padx=16)

        self._ffmpeg_var = tk.StringVar(value="Checking ffmpeg...")
        tk.Label(bottom_bar, textvariable=self._ffmpeg_var, bg=BG, fg=FG_DIM,
                 font=("Segoe UI", 8)).pack(side="left")

        tk.Label(bottom_bar, text=f"version {APP_VERSION}", bg=BG, fg=FG_DIM,
                 font=("Segoe UI", 8)).pack(side="right")

    def _bind_shortcuts(self) -> None:
        self._tree.bind("<space>", self._toggle_selected_rows)
        self._tree.bind("<Delete>", self._remove_selected_rows)
        self._tree.bind("<Control-a>", self._select_all_visible)

    # -- Event queue pump --

    def _post(self, event_type: str, **payload) -> None:
        if not self._closing.is_set():
            self._events.put((event_type, payload))

    def _poll_events(self) -> None:
        if self._closing.is_set():
            return
        processed = 0
        while processed < 150:
            try:
                event_type, payload = self._events.get_nowait()
            except queue.Empty:
                break
            self._handle_event(event_type, payload)
            processed += 1
        self._poll_job = self.after(40, self._poll_events)

    def _handle_event(self, event_type: str, p: dict) -> None:
        if event_type == "download_progress":
            self._ffmpeg_var.set(f"Downloading ffmpeg... {p['pct']}%")
            self._prog_var.set(p["pct"])
        elif event_type == "download_done":
            self._ffmpeg_exe = p["ffmpeg"]
            self._ffprobe_exe = p["ffprobe"] or find_ffprobe(p["ffmpeg"])
            self._ffmpeg_var.set("ffmpeg: " + p["ffmpeg"])
            self._prog_var.set(0)
            if self._item_order and not self._converting:
                self._start_probing()
        elif event_type == "download_error":
            self._ffmpeg_var.set(f"ffmpeg download failed: {p['error']}")
            self._prog_var.set(0)
            messagebox.showerror(
                "FFmpeg missing",
                "Could not download ffmpeg.\n\nInstall manually:\n"
                f"  winget install ffmpeg\n\nError: {p['error']}",
            )
        elif event_type == "probe_item":
            if p["gen"] != self._probe_gen:
                return
            item = self._items.get(p["item_id"])
            if not item:
                return
            meta = p["meta"]
            item.bitrate_kbps = meta["bitrate_kbps"]
            item.sample_rate_hz = meta["sample_rate_hz"]
            item.duration_sec = meta["duration_sec"]
            item.channels = meta["channels"]
            item.has_cover_art = meta["has_cover_art"]
            item.probed = True
            self._refresh_row(item)
        elif event_type == "probe_done":
            if p["gen"] == self._probe_gen and not self._converting:
                self._status_var.set("Ready to convert")
        elif event_type == "convert_item_start":
            item = self._items.get(p["item_id"])
            if item:
                item.status = FileStatus.CONVERTING
                item.progress = 0.0
                self._refresh_row(item, scroll=True)
        elif event_type == "convert_item_progress":
            item = self._items.get(p["item_id"])
            if item and item.status == FileStatus.CONVERTING:
                item.progress = p["pct"]
                self._refresh_row(item)
            self._prog_var.set(p["overall"])
            eta_txt = format_eta(p["eta"])
            suffix = f"  |  ETA {eta_txt}" if eta_txt else ""
            self._status_var.set(
                f"Converting... {p['done']}/{p['total']} ({int(p['overall'])}%){suffix}"
            )
        elif event_type == "convert_item_done":
            item = self._items.get(p["item_id"])
            if item:
                item.status = p["status"]
                item.progress = 100.0 if p["status"] == FileStatus.DONE else 0.0
                item.error_message = p["error"]
                item.out_path = p["out_path"]
                item.out_size_bytes = p["out_size"]
                self._refresh_row(item, scroll=True)
            self._prog_var.set(p["overall"])
            eta_txt = format_eta(p["eta"])
            suffix = f"  |  ETA {eta_txt}" if eta_txt else ""
            self._status_var.set(
                f"Converting... {p['done']}/{p['total']} ({int(p['overall'])}%){suffix}"
            )
        elif event_type == "convert_finished":
            self._conversion_done(
                p["ok"], p["err"], p["skipped"], p["cancelled"], p["elapsed"]
            )

    # -- Lifecycle --

    def _startup_init(self) -> None:
        self._init_ffmpeg()
        if self._cfg.source_dir and os.path.isdir(self._cfg.source_dir):
            self._load_files(self._cfg.source_dir)

    def _get_requested_workers(self) -> int:
        val = self._threads_var.get()
        if val == "Auto":
            return 0
        try:
            return int(val)
        except ValueError:
            return 0

    def _current_settings(self) -> ConversionSettings:
        keep_tags = bool(self._keep_tags_var.get())
        return ConversionSettings(
            target_format=self._target_fmt.get(),
            bitrate_mode=_value_for_label(BITRATE_PRESETS, self._bitrate_var.get()),
            sample_rate_mode=_value_for_label(SAMPLE_RATE_PRESETS, self._samplerate_var.get()),
            keep_metadata=keep_tags,
            keep_cover_art=keep_tags,
            include_subfolders=bool(self._subfolders_var.get()),
            conflict_policy=_value_for_label(CONFLICT_POLICIES, self._conflict_var.get()),
            normalize_loudness=bool(self._loudnorm_var.get()),
            force_mono=bool(self._mono_var.get()),
            max_workers=self._get_requested_workers(),
        )

    def _save_current_config(self) -> None:
        s = self._current_settings()
        self._cfg.source_dir = self.source_dir.get()
        self._cfg.output_dir = self.output_dir.get()
        self._cfg.target_format = s.target_format
        self._cfg.bitrate_mode = s.bitrate_mode
        self._cfg.sample_rate_mode = s.sample_rate_mode
        self._cfg.keep_metadata = s.keep_metadata
        self._cfg.keep_cover_art = s.keep_cover_art
        self._cfg.include_subfolders = s.include_subfolders
        self._cfg.conflict_policy = s.conflict_policy
        self._cfg.normalize_loudness = s.normalize_loudness
        self._cfg.force_mono = s.force_mono
        self._cfg.max_workers = s.max_workers
        try:
            self._cfg.window_geometry = self.geometry()
        except tk.TclError:
            pass
        save_config(self._cfg, self._config_path)

    def _on_close(self) -> None:
        self._closing.set()
        self._probe_gen += 1
        self._engine.cancel_all()
        if self._dnd:
            self._dnd.detach()
        if self._poll_job:
            try:
                self.after_cancel(self._poll_job)
            except tk.TclError:
                pass
        self._save_current_config()
        self.destroy()

    # -- FFmpeg discovery / download --

    def _init_ffmpeg(self) -> None:
        exe = find_ffmpeg()
        probe = find_ffprobe(exe)
        if exe and probe:
            self._ffmpeg_exe = exe
            self._ffprobe_exe = probe
            self._ffmpeg_var.set("ffmpeg: " + exe)
        elif exe:
            self._ffmpeg_exe = exe
            self._ffprobe_exe = None
            self._ffmpeg_var.set("ffmpeg: " + exe + " (ffprobe missing)")
        else:
            self._ffmpeg_var.set("ffmpeg not found - downloading...")
            threading.Thread(target=self._download_ffmpeg_worker, daemon=True).start()

    def _download_ffmpeg_worker(self) -> None:
        try:
            ffmpeg_path, ffprobe_path = download_ffmpeg(
                progress_cb=lambda pct: self._post("download_progress", pct=pct),
                cancel_event=self._closing,
            )
            self._post("download_done", ffmpeg=ffmpeg_path, ffprobe=ffprobe_path)
        except InterruptedError:
            return
        except Exception as e:
            self._post("download_error", error=str(e))

    # -- Source / Output / Drag & Drop --

    def _suggest_default_output(self, base_dir: str) -> None:
        if not self.output_dir.get() and base_dir:
            self.output_dir.set(os.path.join(base_dir, "converted"))

    def _pick_source(self) -> None:
        if self._converting:
            return
        initial = self.source_dir.get() if os.path.isdir(self.source_dir.get()) else None
        d = filedialog.askdirectory(title="Select source folder (audio files)", initialdir=initial)
        if not d:
            return
        self.source_dir.set(d)
        self._suggest_default_output(d)
        self._load_files(d)

    def _add_files_dialog(self) -> None:
        if self._converting:
            return
        exts = " ".join(f"*{e}" for e in sorted(AUDIO_EXTENSIONS))
        initial = self.source_dir.get() if os.path.isdir(self.source_dir.get()) else None
        paths = filedialog.askopenfilenames(
            title="Add audio files",
            initialdir=initial,
            filetypes=[("Audio files", exts), ("All files", "*.*")],
        )
        if not paths:
            return
        items = [it for p in paths if (it := make_audio_item(p)) is not None]
        if items:
            first_dir = os.path.dirname(items[0].src_path)
            if not self.source_dir.get():
                self.source_dir.set(first_dir)
            self._suggest_default_output(first_dir)
            self._append_items(items)

    def _on_files_dropped(self, paths: list[str]) -> None:
        if self._converting or not paths:
            return
        items = collect_dropped_paths(paths, recursive=bool(self._subfolders_var.get()))
        if not items:
            self._status_var.set("No supported audio files in dropped items")
            return
        first_base = paths[0] if os.path.isdir(paths[0]) else os.path.dirname(paths[0])
        if not self.source_dir.get():
            self.source_dir.set(first_base)
        self._suggest_default_output(first_base)
        self._append_items(items)

    def _pick_output(self) -> None:
        if self._converting:
            return
        initial = self.output_dir.get() if os.path.isdir(self.output_dir.get()) else None
        d = filedialog.askdirectory(title="Select output folder", initialdir=initial)
        if not d:
            return
        self.output_dir.set(d)

    def _open_output_folder(self) -> None:
        out = self.output_dir.get()
        if out and os.path.isdir(out):
            _open_in_explorer(out)

    def _on_subfolders_toggled(self) -> None:
        if self._converting:
            return
        src = self.source_dir.get()
        if src and os.path.isdir(src):
            self._load_files(src)

    def _load_files(self, folder: str) -> None:
        try:
            scanned = scan_audio_files(folder, recursive=bool(self._subfolders_var.get()))
        except OSError as e:
            messagebox.showerror("Folder error", f"Cannot read folder:\n{e}")
            return

        self._retry_btn.pack_forget()
        self._open_out_btn.pack_forget()
        self._items.clear()
        self._item_order.clear()
        for item in scanned:
            self._items[item.id] = item
            self._item_order.append(item.id)

        self._rebuild_tree()
        self._update_count_label()
        n = len(self._item_order)
        self._status_var.set("Reading file info..." if n else "No audio files found")
        self._prog_var.set(0)
        self._probe_gen += 1
        if n:
            self._start_probing()

    def _append_items(self, new_items: list[AudioItem]) -> None:
        existing_paths = {
            os.path.normcase(os.path.abspath(it.src_path))
            for it in self._items.values()
        }
        added: list[AudioItem] = []
        for item in new_items:
            norm = os.path.normcase(os.path.abspath(item.src_path))
            if norm in existing_paths:
                continue
            existing_paths.add(norm)
            self._items[item.id] = item
            self._item_order.append(item.id)
            added.append(item)

        if not added:
            self._status_var.set("Dropped files are already in the list")
            return

        self._rebuild_tree()
        self._update_count_label()
        self._start_probing(only_unprobed=True)

    def _start_probing(self, only_unprobed: bool = False) -> None:
        self._probe_gen += 1
        gen = self._probe_gen
        snapshot = [
            (iid, self._items[iid].src_path)
            for iid in self._item_order
            if not only_unprobed or not self._items[iid].probed
        ]
        if not snapshot:
            return
        ffprobe_exe = self._ffprobe_exe or find_ffprobe(self._ffmpeg_exe)
        self._status_var.set("Reading file info...")
        threading.Thread(
            target=self._probe_worker,
            args=(gen, snapshot, ffprobe_exe),
            daemon=True,
        ).start()

    def _probe_worker(self, gen: int, snapshot: list[tuple[str, str]], ffprobe_exe: Optional[str]) -> None:
        completed = probe_files_parallel(
            snapshot,
            ffprobe_exe=ffprobe_exe,
            on_result=lambda iid, meta: self._post("probe_item", gen=gen, item_id=iid, meta=meta),
            is_cancelled=lambda: self._closing.is_set() or gen != self._probe_gen,
        )
        if completed:
            self._post("probe_done", gen=gen)

    # -- Table rendering, sorting, filtering, selection --

    def _update_count_label(self) -> None:
        total = len(self._item_order)
        if total == 0:
            self._count_var.set("")
            return
        checked = sum(1 for iid in self._item_order if self._items[iid].selected)
        self._count_var.set(f"{checked}/{total} selected")

    def _visible_item_ids(self) -> list[str]:
        query = self._search_var.get().strip().lower()
        if not query:
            return list(self._item_order)
        result = []
        for iid in self._item_order:
            it = self._items[iid]
            if (
                query in it.display_name.lower()
                or query in it.src_format.lower()
                or query in it.status.value.lower()
            ):
                result.append(iid)
        return result

    def _rebuild_tree(self) -> None:
        for row in self._tree.get_children():
            self._tree.delete(row)
        for idx, iid in enumerate(self._visible_item_ids()):
            item = self._items[iid]
            stripe = "odd" if idx % 2 else "even"
            tags = self._compute_tags(item, stripe)
            self._tree.insert("", "end", iid=item.id, values=self._row_values(item), tags=tags)

    def _compute_tags(self, item: AudioItem, stripe: str) -> list[str]:
        tags = [stripe]
        if not item.selected:
            tags.append("unchecked")
            return tags
        status_tag = item.status.value.lower()
        if status_tag in ("queued", "progress", "done", "error", "skipped", "cancelled"):
            tags.append(status_tag)
        return tags

    def _status_text(self, item: AudioItem) -> str:
        if item.status == FileStatus.CONVERTING and item.progress > 0:
            return f"{int(item.progress)}%"
        return item.status.value

    def _row_values(self, item: AudioItem) -> tuple[str, ...]:
        if item.probed:
            params = resolve_output_params(
                self._current_settings(), item.bitrate_kbps, item.sample_rate_hz
            )
            to_fmt, to_br, to_sr = params.to_fmt_label, params.to_br_label, params.to_sr_label
        else:
            to_fmt, to_br, to_sr = "...", "...", "..."
        return (
            CHECK_ON if item.selected else CHECK_OFF,
            item.display_name,
            item.src_format,
            item.duration_label,
            item.size_label,
            item.bitrate_label,
            item.samplerate_label,
            to_fmt,
            to_br,
            to_sr,
            self._status_text(item),
        )

    def _refresh_row(self, item: AudioItem, scroll: bool = False) -> None:
        if not self._tree.exists(item.id):
            return
        cur_tags = self._tree.item(item.id, "tags")
        stripe = "odd" if "odd" in cur_tags else "even"
        self._tree.item(item.id, values=self._row_values(item), tags=self._compute_tags(item, stripe))
        if scroll:
            self._tree.see(item.id)

    def _sort_by(self, col: str) -> None:
        if self._sort_col == col:
            self._sort_desc = not self._sort_desc
        else:
            self._sort_col = col
            self._sort_desc = False

        settings = self._current_settings()

        def _key(iid: str):
            it = self._items[iid]
            if col == "name":
                return it.display_name.lower()
            if col == "format":
                return it.src_format
            if col == "duration":
                return it.duration_sec or 0.0
            if col == "size":
                return it.size_bytes
            if col == "bitrate":
                return it.bitrate_kbps or 0
            if col == "samplerate":
                return it.sample_rate_hz or 0
            if col == "tofmt":
                return resolve_output_params(settings, it.bitrate_kbps, it.sample_rate_hz).to_fmt_label
            if col == "tobr":
                return resolve_output_params(settings, it.bitrate_kbps, it.sample_rate_hz).to_br_label
            if col == "tosr":
                return resolve_output_params(settings, it.bitrate_kbps, it.sample_rate_hz).sample_rate_hz
            if col == "status":
                return it.status.value
            return it.display_name.lower()

        self._item_order.sort(key=_key, reverse=self._sort_desc)

        for cid, heading, *_ in COLUMNS:
            if cid == "chk":
                continue
            arrow = (" \u25bc" if self._sort_desc else " \u25b2") if cid == col else ""
            self._tree.heading(cid, text=heading + arrow)

        self._rebuild_tree()

    def _toggle_select_all(self) -> None:
        if self._converting or not self._item_order:
            return
        visible = self._visible_item_ids()
        all_checked = all(self._items[iid].selected for iid in visible)
        new_val = not all_checked
        for iid in visible:
            self._items[iid].selected = new_val
            self._refresh_row(self._items[iid])
        self._tree.heading("chk", text=CHECK_ON if new_val else CHECK_OFF)
        self._update_count_label()

    def _on_tree_click(self, event) -> None:
        if self._converting:
            return
        region = self._tree.identify_region(event.x, event.y)
        col = self._tree.identify_column(event.x)
        if region == "cell" and col == "#1":
            iid = self._tree.identify_row(event.y)
            if iid and iid in self._items:
                item = self._items[iid]
                item.selected = not item.selected
                self._refresh_row(item)
                self._update_count_label()

    def _toggle_selected_rows(self, _event=None) -> str:
        if self._converting:
            return "break"
        for iid in self._tree.selection():
            if iid in self._items:
                item = self._items[iid]
                item.selected = not item.selected
                self._refresh_row(item)
        self._update_count_label()
        return "break"

    def _remove_selected_rows(self, _event=None) -> str:
        if self._converting:
            return "break"
        sel = set(self._tree.selection())
        if not sel:
            return "break"
        self._item_order = [iid for iid in self._item_order if iid not in sel]
        for iid in sel:
            self._items.pop(iid, None)
        self._rebuild_tree()
        self._update_count_label()
        return "break"

    def _select_all_visible(self, _event=None) -> str:
        children = self._tree.get_children()
        if children:
            self._tree.selection_set(children)
        return "break"

    def _on_right_click(self, event) -> None:
        iid = self._tree.identify_row(event.y)
        if not iid or iid not in self._items:
            return
        if iid not in self._tree.selection():
            self._tree.selection_set(iid)
        item = self._items[iid]

        self._ctx_menu.delete(0, "end")
        if not self._converting:
            toggle_lbl = "Uncheck" if item.selected else "Check"
            self._ctx_menu.add_command(label=toggle_lbl, command=self._toggle_selected_rows)
        self._ctx_menu.add_command(
            label="Show Source in Explorer",
            command=lambda p=item.src_path: _open_in_explorer(p, select_file=True),
        )
        if item.out_path and os.path.isfile(item.out_path):
            self._ctx_menu.add_command(
                label="Show Output in Explorer",
                command=lambda p=item.out_path: _open_in_explorer(p, select_file=True),
            )
        if item.error_message:
            self._ctx_menu.add_command(
                label="Show Error Details",
                command=lambda it=item: messagebox.showerror(
                    f"Error details: {it.filename}", it.error_message
                ),
            )
        if not self._converting:
            self._ctx_menu.add_separator()
            self._ctx_menu.add_command(label="Remove from List", command=self._remove_selected_rows)
        self._ctx_menu.tk_popup(event.x_root, event.y_root)

    def _on_settings_changed(self, _event=None) -> None:
        if self._converting:
            return
        for item_id in self._item_order:
            self._refresh_row(self._items[item_id])

    def _on_row_double_click(self, _event=None) -> None:
        sel = self._tree.selection()
        if not sel:
            return
        item = self._items.get(sel[0])
        if not item:
            return
        if item.error_message:
            messagebox.showerror(f"Error details: {item.filename}", item.error_message)
        elif item.out_path and os.path.isfile(item.out_path):
            _open_in_explorer(item.out_path, select_file=True)

    def _set_controls_locked(self, locked: bool) -> None:
        btn_state = ["disabled"] if locked else ["!disabled"]
        combo_state = "disabled" if locked else "readonly"
        for btn in (self._src_btn, self._add_files_btn, self._out_btn,
                    self._subfolders_cb, self._tags_cb, self._loudnorm_cb, self._mono_cb):
            btn.state(btn_state)
        for cb in (self._fmt_combo, self._br_combo, self._sr_combo,
                   self._conflict_combo, self._threads_combo):
            cb.configure(state=combo_state)

        if locked:
            self._convert_btn.grid_remove()
            self._stop_btn.state(["!disabled"])
            self._stop_btn.grid(row=0, column=6, sticky="e")
            self._retry_btn.pack_forget()
            self._open_out_btn.pack_forget()
        else:
            self._stop_btn.grid_remove()
            self._convert_btn.state(["!disabled"])
            self._convert_btn.grid(row=0, column=6, sticky="e")

    # -- Conversion --

    def _start_conversion(self, only_ids: Optional[list[str]] = None) -> None:
        if self._converting:
            return
        if only_ids is not None:
            target_ids = list(only_ids)
        else:
            target_ids = [iid for iid in self._item_order if self._items[iid].selected]

        if not target_ids:
            messagebox.showwarning("No files selected", "Please select at least one audio file to convert.")
            return
        out_dir = self.output_dir.get()
        if not out_dir:
            messagebox.showwarning("No output", "Please select an output folder.")
            return
        try:
            os.makedirs(out_dir, exist_ok=True)
        except OSError as e:
            messagebox.showerror("Output error", f"Cannot access output folder:\n{e}")
            return
        if not self._ffmpeg_exe or not os.path.isfile(self._ffmpeg_exe):
            exe = find_ffmpeg()
            if not exe:
                messagebox.showerror("FFmpeg missing", "ffmpeg is not available yet.")
                return
            self._ffmpeg_exe = exe

        self._converting = True
        self._set_controls_locked(True)
        self._prog_var.set(0)

        items_snapshot = [self._items[i] for i in target_ids if i in self._items]
        for item in items_snapshot:
            item.status = FileStatus.QUEUED
            item.progress = 0.0
            item.error_message = ""
            item.out_size_bytes = None
            self._refresh_row(item)

        settings = self._current_settings()
        workers = settings.max_workers or default_worker_count()
        self._status_var.set(f"Starting conversion ({workers} threads)...")
        ffmpeg_exe = self._ffmpeg_exe

        threading.Thread(
            target=self._convert_worker,
            args=(items_snapshot, settings, out_dir, ffmpeg_exe),
            daemon=True,
        ).start()

    def _stop_conversion(self) -> None:
        if not self._converting:
            return
        self._stop_btn.state(["disabled"])
        self._status_var.set("Stopping...")
        threading.Thread(target=self._engine.cancel_all, daemon=True).start()

    def _retry_failed(self) -> None:
        failed_ids = [
            iid for iid in self._item_order
            if self._items[iid].status in (FileStatus.ERROR, FileStatus.CANCELLED)
        ]
        if failed_ids:
            self._start_conversion(only_ids=failed_ids)

    def _convert_worker(
        self,
        items_snapshot: list[AudioItem],
        settings: ConversionSettings,
        out_dir: str,
        ffmpeg_exe: str,
    ) -> None:
        total = len(items_snapshot)
        done_counter = {"n": 0}

        def _on_start(item_id: str) -> None:
            self._post("convert_item_start", item_id=item_id)

        def _on_progress(item_id: str, pct: float, overall: float, eta: Optional[float]) -> None:
            self._post(
                "convert_item_progress",
                item_id=item_id,
                pct=pct,
                overall=overall,
                eta=eta,
                done=done_counter["n"],
                total=total,
            )

        def _on_done(
            item_id: str,
            status: FileStatus,
            err_msg: str,
            out_file: str,
            out_size: Optional[int],
            overall: float,
            done: int,
            tot: int,
            eta: Optional[float],
        ) -> None:
            done_counter["n"] = done
            self._post(
                "convert_item_done",
                item_id=item_id,
                status=status,
                error=err_msg,
                out_path=out_file,
                out_size=out_size,
                overall=overall,
                done=done,
                total=tot,
                eta=eta,
            )

        summary = self._engine.run_batch(
            ffmpeg_exe=ffmpeg_exe,
            items=items_snapshot,
            out_dir=out_dir,
            settings=settings,
            on_item_start=_on_start,
            on_item_progress=_on_progress,
            on_item_done=_on_done,
        )
        self._post("convert_finished", **summary)

    def _size_savings_summary(self) -> str:
        done_items = [
            it for it in self._items.values()
            if it.status == FileStatus.DONE and it.out_size_bytes is not None
        ]
        if not done_items:
            return ""
        src_total = sum(it.size_bytes for it in done_items)
        out_total = sum(it.out_size_bytes or 0 for it in done_items)
        return f"  |  {format_bytes(src_total)} -> {format_bytes(out_total)}"

    def _conversion_done(
        self, ok_count: int, err_count: int, skip_count: int, cancel_count: int, elapsed: float
    ) -> None:
        self._converting = False
        self._set_controls_locked(False)
        elapsed_str = f"{elapsed:.1f}s"

        if ok_count > 0 and os.path.isdir(self.output_dir.get()):
            self._open_out_btn.pack(side="right", padx=(0, 8))

        has_retryable = any(
            self._items[iid].status in (FileStatus.ERROR, FileStatus.CANCELLED)
            for iid in self._item_order
        )
        if has_retryable:
            self._retry_btn.pack(side="right", padx=(0, 8))
        else:
            self._retry_btn.pack_forget()

        savings = self._size_savings_summary()

        if cancel_count > 0:
            self._status_var.set(
                f"Cancelled after {elapsed_str}: {ok_count} done, {cancel_count} cancelled, {err_count} failed"
            )
            return

        self._prog_var.set(100)
        if err_count == 0:
            skip_part = f", {skip_count} skipped" if skip_count else ""
            self._status_var.set(f"All done in {elapsed_str}! ({ok_count} converted{skip_part}){savings}")
            messagebox.showinfo(
                "Done!",
                f"Conversion complete in {elapsed_str}!\nConverted: {ok_count}{skip_part}{savings}",
            )
        elif ok_count == 0:
            self._status_var.set(f"Failed ({err_count} errors — double-click row for details)")
            messagebox.showerror(
                "Conversion failed",
                f"All {err_count} files failed.\nDouble-click any Error row to see details.",
            )
        else:
            self._status_var.set(
                f"Finished in {elapsed_str}: {ok_count} done, {err_count} failed (double-click Error row)"
            )
            messagebox.showwarning(
                "Completed with issues",
                f"Converted: {ok_count}\nFailed: {err_count}\nSkipped: {skip_count}\n\n"
                "Double-click any Error row to see details.",
            )


def main() -> None:
    enable_high_dpi()
    app = ConverterApp()
    app.mainloop()
