import os
import queue
import threading
import tkinter as tk
from tkinter import filedialog, messagebox, ttk
from typing import Optional

from core.config import AppConfig, load_config, save_config
from core.engine import ConversionEngine
from core.ffmpeg_manager import download_ffmpeg, find_ffmpeg, find_ffprobe
from core.models import (
    APP_VERSION,
    OUTPUT_FORMATS,
    AudioItem,
    ConversionSettings,
    FileStatus,
    make_safe_output_path,
    resolve_output_params,
)
from core.probe import probe_audio_file, scan_audio_files
from ui.theme import ACCENT, BG, BG2, FG, FG_DIM, GREEN, RED, ROW_EVEN, ROW_ODD, YELLOW, apply_theme


class ConverterApp(tk.Tk):
    def __init__(self, config_path: Optional[str] = None):
        super().__init__()
        self._config_path = config_path
        self._cfg: AppConfig = load_config(config_path)

        self.title("Audio Converter")
        self._apply_initial_geometry()
        self.minsize(1024, 680)
        self.configure(bg=BG)

        self.source_dir = tk.StringVar(value=self._cfg.source_dir)
        self.output_dir = tk.StringVar(value=self._cfg.output_dir)
        initial_fmt = self._cfg.target_format if self._cfg.target_format in OUTPUT_FORMATS else "mp3"
        self._target_fmt = tk.StringVar(value=initial_fmt)

        self._items: dict[str, AudioItem] = {}
        self._item_order: list[str] = []
        self._converting = False
        self._ffmpeg_exe: Optional[str] = None
        self._ffprobe_exe: Optional[str] = None

        self._probe_gen = 0
        self._closing = threading.Event()
        self._engine = ConversionEngine()
        self._events: queue.Queue = queue.Queue()

        apply_theme(self)
        self._build_ui()
        self.protocol("WM_DELETE_WINDOW", self._on_close)

        self._poll_job = self.after(40, self._poll_events)
        self.after(150, self._startup_init)

    def _apply_initial_geometry(self) -> None:
        sw = self.winfo_screenwidth()
        sh = self.winfo_screenheight()
        if self._cfg.window_geometry:
            self.geometry(self._cfg.window_geometry)
            return
        win_w = min(1280, max(1024, sw - 80))
        win_h = min(860, max(680, sh - 100))
        self.geometry(f"{win_w}x{win_h}")

    def _build_ui(self) -> None:
        top = tk.Frame(self, bg=BG, pady=12, padx=16)
        top.pack(fill="x")
        top.columnconfigure(1, weight=1)
        top.columnconfigure(3, weight=1)

        self._src_btn = ttk.Button(top, text="Source", style="App.TButton",
                                   command=self._pick_source)
        self._src_btn.grid(row=0, column=0, sticky="w")
        tk.Label(top, textvariable=self.source_dir, bg=BG, fg=FG_DIM,
                 font=("Segoe UI", 9), anchor="w", padx=8).grid(
                     row=0, column=1, sticky="ew", padx=(0, 12))

        self._out_btn = ttk.Button(top, text="Output", style="App.TButton",
                                   command=self._pick_output)
        self._out_btn.grid(row=0, column=2, sticky="w")
        tk.Label(top, textvariable=self.output_dir, bg=BG, fg=FG_DIM,
                 font=("Segoe UI", 9), anchor="w", padx=8).grid(
                     row=0, column=3, sticky="ew", padx=(0, 12))

        self._fmt_combo = ttk.Combobox(
            top,
            textvariable=self._target_fmt,
            values=list(OUTPUT_FORMATS.keys()),
            state="readonly",
            width=7,
            font=("Segoe UI", 10),
        )
        self._fmt_combo.grid(row=0, column=4, sticky="e", padx=(0, 12))
        self._fmt_combo.bind("<<ComboboxSelected>>", self._on_fmt_changed)

        self._convert_btn = ttk.Button(top, text="Convert", style="Convert.TButton",
                                       command=self._start_conversion)
        self._convert_btn.grid(row=0, column=5, sticky="e")

        tk.Frame(self, bg=ACCENT, height=1).pack(fill="x")

        info_frame = tk.Frame(self, bg=BG2, pady=6, padx=16)
        info_frame.pack(fill="x")

        self._status_var = tk.StringVar(value="No folder selected")
        tk.Label(info_frame, textvariable=self._status_var, bg=BG2, fg=FG_DIM,
                 font=("Segoe UI", 9)).pack(side="left")

        self._count_var = tk.StringVar(value="")
        tk.Label(info_frame, textvariable=self._count_var, bg=BG2, fg=FG,
                 font=("Segoe UI", 9, "bold")).pack(side="right")

        self._prog_var = tk.DoubleVar(value=0)
        ttk.Progressbar(
            self,
            variable=self._prog_var,
            maximum=100,
            mode="determinate",
            style="Green.Horizontal.TProgressbar",
        ).pack(fill="x")

        table_frame = tk.Frame(self, bg=BG)
        table_frame.pack(fill="both", expand=True, padx=16, pady=12)

        cols = ("name", "format", "bitrate", "samplerate",
                "tofmt", "tobr", "tosr", "status")
        self._tree = ttk.Treeview(table_frame, columns=cols, show="headings",
                                  selectmode="browse")
        self._tree.heading("name",       text="File name")
        self._tree.heading("format",     text="Format")
        self._tree.heading("bitrate",    text="Bitrate")
        self._tree.heading("samplerate", text="Sample Rate")
        self._tree.heading("tofmt",      text="To Format")
        self._tree.heading("tobr",       text="To Bitrate")
        self._tree.heading("tosr",       text="To Sample Rate")
        self._tree.heading("status",     text="Status")
        self._tree.column("name",       width=310, stretch=True,  anchor="w")
        self._tree.column("format",     width=75,  stretch=False, anchor="center")
        self._tree.column("bitrate",    width=90,  stretch=False, anchor="center")
        self._tree.column("samplerate", width=95,  stretch=False, anchor="center")
        self._tree.column("tofmt",      width=85,  stretch=False, anchor="center")
        self._tree.column("tobr",       width=90,  stretch=False, anchor="center")
        self._tree.column("tosr",       width=105, stretch=False, anchor="center")
        self._tree.column("status",     width=90,  stretch=False, anchor="center")

        vsb = ttk.Scrollbar(table_frame, orient="vertical", command=self._tree.yview)
        self._tree.configure(yscrollcommand=vsb.set)
        self._tree.pack(side="left", fill="both", expand=True)
        vsb.pack(side="right", fill="y")

        self._tree.tag_configure("odd",       background=ROW_ODD)
        self._tree.tag_configure("even",      background=ROW_EVEN)
        self._tree.tag_configure("progress",  foreground=YELLOW)
        self._tree.tag_configure("done",      foreground=GREEN)
        self._tree.tag_configure("skipped",   foreground=FG_DIM)
        self._tree.tag_configure("cancelled", foreground=FG_DIM)
        self._tree.tag_configure("error",     foreground=RED)
        self._tree.bind("<Double-1>", self._on_row_double_click)

        bottom_bar = tk.Frame(self, bg=BG)
        bottom_bar.pack(side="bottom", fill="x", pady=4, padx=16)

        self._ffmpeg_var = tk.StringVar(value="Checking ffmpeg...")
        tk.Label(bottom_bar, textvariable=self._ffmpeg_var, bg=BG, fg=FG_DIM,
                 font=("Segoe UI", 8)).pack(side="left")

        tk.Label(bottom_bar, text=f"version {APP_VERSION}", bg=BG, fg=FG_DIM,
                 font=("Segoe UI", 8)).pack(side="right")

    # -- Event queue pump (100% main-thread UI updates) --

    def _post(self, event_type: str, **payload) -> None:
        if not self._closing.is_set():
            self._events.put((event_type, payload))

    def _poll_events(self) -> None:
        if self._closing.is_set():
            return
        processed = 0
        while processed < 100:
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
                self._refresh_row(item, scroll=True)
        elif event_type == "convert_item_done":
            item = self._items.get(p["item_id"])
            if item:
                item.status = p["status"]
                item.error_message = p["error"]
                item.out_path = p["out_path"]
                item.out_size_bytes = p["out_size"]
                self._refresh_row(item, scroll=True)
            self._prog_var.set(p["pct"])
            self._status_var.set(f"Converting... {p['done']}/{p['total']}")
        elif event_type == "convert_finished":
            self._conversion_done(p["ok"], p["err"], p["skipped"], p["cancelled"])

    # -- Lifecycle --

    def _startup_init(self) -> None:
        self._init_ffmpeg()
        if self._cfg.source_dir and os.path.isdir(self._cfg.source_dir):
            self._load_files(self._cfg.source_dir)

    def _save_current_config(self) -> None:
        self._cfg.source_dir = self.source_dir.get()
        self._cfg.output_dir = self.output_dir.get()
        self._cfg.target_format = self._target_fmt.get()
        try:
            self._cfg.window_geometry = self.geometry()
        except tk.TclError:
            pass
        save_config(self._cfg, self._config_path)

    def _on_close(self) -> None:
        self._closing.set()
        self._probe_gen += 1
        self._engine.cancel_all()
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

    # -- Folder picking & probing --

    def _pick_source(self) -> None:
        if self._converting:
            return
        initial = self.source_dir.get() if os.path.isdir(self.source_dir.get()) else None
        d = filedialog.askdirectory(title="Select source folder (audio files)", initialdir=initial)
        if not d:
            return
        self.source_dir.set(d)
        self._load_files(d)

    def _pick_output(self) -> None:
        if self._converting:
            return
        initial = self.output_dir.get() if os.path.isdir(self.output_dir.get()) else None
        d = filedialog.askdirectory(title="Select output folder", initialdir=initial)
        if not d:
            return
        self.output_dir.set(d)

    def _current_settings(self) -> ConversionSettings:
        return ConversionSettings(target_format=self._target_fmt.get())

    def _load_files(self, folder: str) -> None:
        try:
            scanned = scan_audio_files(folder, recursive=False)
        except OSError as e:
            messagebox.showerror("Folder error", f"Cannot read folder:\n{e}")
            return

        self._items.clear()
        self._item_order.clear()
        for row in self._tree.get_children():
            self._tree.delete(row)

        for idx, item in enumerate(scanned):
            self._items[item.id] = item
            self._item_order.append(item.id)
            stripe = "odd" if idx % 2 else "even"
            self._tree.insert(
                "", "end", iid=item.id,
                values=self._row_values(item),
                tags=(stripe,),
            )

        n = len(self._item_order)
        self._count_var.set(f"{n} file{'s' if n != 1 else ''} found")
        self._status_var.set("Reading file info..." if n else "No audio files found")
        self._prog_var.set(0)
        self._probe_gen += 1
        if n:
            self._start_probing()

    def _start_probing(self) -> None:
        self._probe_gen += 1
        gen = self._probe_gen
        snapshot = [(item_id, self._items[item_id].src_path) for item_id in self._item_order]
        ffprobe_exe = self._ffprobe_exe or find_ffprobe(self._ffmpeg_exe)
        self._status_var.set("Reading file info...")
        threading.Thread(
            target=self._probe_worker,
            args=(gen, snapshot, ffprobe_exe),
            daemon=True,
        ).start()

    def _probe_worker(self, gen: int, snapshot: list[tuple[str, str]], ffprobe_exe: Optional[str]) -> None:
        for item_id, path in snapshot:
            if self._closing.is_set() or gen != self._probe_gen:
                return
            meta = probe_audio_file(path, ffprobe_exe=ffprobe_exe)
            if self._closing.is_set() or gen != self._probe_gen:
                return
            self._post("probe_item", gen=gen, item_id=item_id, meta=meta)
        self._post("probe_done", gen=gen)

    def _row_values(self, item: AudioItem) -> tuple[str, ...]:
        if item.probed:
            params = resolve_output_params(
                self._current_settings(), item.bitrate_kbps, item.sample_rate_hz
            )
            to_fmt, to_br, to_sr = params.to_fmt_label, params.to_br_label, params.to_sr_label
        else:
            to_fmt, to_br, to_sr = "...", "...", "..."
        return (
            item.filename,
            item.src_format,
            item.bitrate_label,
            item.samplerate_label,
            to_fmt,
            to_br,
            to_sr,
            item.status.value,
        )

    def _refresh_row(self, item: AudioItem, scroll: bool = False) -> None:
        if not self._tree.exists(item.id):
            return
        existing_tags = [
            t for t in self._tree.item(item.id, "tags")
            if t in ("odd", "even")
        ]
        status_tag = item.status.value.lower()
        if status_tag in ("progress", "done", "error", "skipped", "cancelled"):
            existing_tags.append(status_tag)
        self._tree.item(item.id, values=self._row_values(item), tags=existing_tags)
        if scroll:
            self._tree.see(item.id)

    def _on_fmt_changed(self, _event=None) -> None:
        if self._converting:
            return
        for item_id in self._item_order:
            self._refresh_row(self._items[item_id])

    def _on_row_double_click(self, _event=None) -> None:
        sel = self._tree.selection()
        if not sel:
            return
        item = self._items.get(sel[0])
        if item and item.error_message:
            messagebox.showerror(f"Error details: {item.filename}", item.error_message)

    def _set_controls_locked(self, locked: bool) -> None:
        btn_state = ["disabled"] if locked else ["!disabled"]
        self._convert_btn.state(btn_state)
        self._src_btn.state(btn_state)
        self._out_btn.state(btn_state)
        self._fmt_combo.configure(state="disabled" if locked else "readonly")

    # -- Conversion --

    def _start_conversion(self) -> None:
        if self._converting:
            return
        if not self._item_order:
            messagebox.showwarning("No files", "Please select a source folder with audio files.")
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
        self._engine.reset_cancel()
        self._set_controls_locked(True)

        settings = self._current_settings()
        items_snapshot = [self._items[i] for i in self._item_order]
        ffmpeg_exe = self._ffmpeg_exe

        threading.Thread(
            target=self._convert_worker,
            args=(items_snapshot, settings, out_dir, ffmpeg_exe),
            daemon=True,
        ).start()

    def _convert_worker(
        self,
        items_snapshot: list[AudioItem],
        settings: ConversionSettings,
        out_dir: str,
        ffmpeg_exe: str,
    ) -> None:
        total = len(items_snapshot)
        done = 0
        ok_count = 0
        err_count = 0
        skip_count = 0
        cancel_count = 0
        ext = OUTPUT_FORMATS[settings.target_format].ext
        used_paths: set[str] = set()

        for item in items_snapshot:
            if self._closing.is_set() or self._engine.is_cancelled:
                cancel_count += 1
                continue

            out_file, should_skip = make_safe_output_path(
                item.src_path, out_dir, ext, used_paths,
                rel_subdir=item.rel_path,
                conflict_policy=settings.conflict_policy,
            )
            if should_skip:
                skip_count += 1
                done += 1
                self._post(
                    "convert_item_done",
                    item_id=item.id,
                    status=FileStatus.SKIPPED,
                    error="",
                    out_path=out_file,
                    out_size=None,
                    pct=done * 100 / total,
                    done=done,
                    total=total,
                )
                continue

            self._post("convert_item_start", item_id=item.id)
            success, err_msg, cancelled = self._engine.convert_file(
                ffmpeg_exe, item, out_file, settings
            )
            if self._closing.is_set():
                return

            done += 1
            if cancelled:
                cancel_count += 1
                status = FileStatus.CANCELLED
                out_size = None
            elif success:
                ok_count += 1
                status = FileStatus.DONE
                out_size = os.path.getsize(out_file) if os.path.isfile(out_file) else None
            else:
                err_count += 1
                status = FileStatus.ERROR
                out_size = None

            self._post(
                "convert_item_done",
                item_id=item.id,
                status=status,
                error=err_msg,
                out_path=out_file,
                out_size=out_size,
                pct=done * 100 / total,
                done=done,
                total=total,
            )

        self._post(
            "convert_finished",
            ok=ok_count,
            err=err_count,
            skipped=skip_count,
            cancelled=cancel_count,
        )

    def _conversion_done(self, ok_count: int, err_count: int, skip_count: int, cancel_count: int) -> None:
        self._converting = False
        self._set_controls_locked(False)
        if cancel_count == 0:
            self._prog_var.set(100)
        if err_count == 0 and cancel_count == 0:
            self._status_var.set(f"All done! ({ok_count} converted)")
            messagebox.showinfo("Done!", f"Conversion complete! ({ok_count} files)")
        elif ok_count == 0 and err_count > 0:
            self._status_var.set(f"Failed ({err_count} errors — double-click row for details)")
            messagebox.showerror(
                "Conversion failed",
                f"All {err_count} files failed.\nDouble-click any Error row to see details.",
            )
        else:
            self._status_var.set(
                f"Finished: {ok_count} done, {err_count} failed, {skip_count} skipped"
            )
            messagebox.showwarning(
                "Completed with issues",
                f"Converted: {ok_count}\nFailed: {err_count}\nSkipped: {skip_count}\n\n"
                "Double-click any Error row to see details.",
            )


def main() -> None:
    app = ConverterApp()
    app.mainloop()
