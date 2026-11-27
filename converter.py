import tkinter as tk
from tkinter import ttk, filedialog, messagebox
import threading
import subprocess
import os
import sys
import zipfile
import urllib.request
import shutil
import json

APP_NAME = "AudioConverter"
APP_VERSION = "0.2.1"

SUBPROCESS_FLAGS = getattr(subprocess, "CREATE_NO_WINDOW", 0)

FFMPEG_URL = (
    "https://github.com/BtbN/FFmpeg-Builds/releases/download/latest/"
    "ffmpeg-master-latest-win64-gpl.zip"
)

AUDIO_EXTENSIONS = {
    ".m4a", ".aac", ".mp3", ".flac", ".wav", ".ogg", ".oga",
    ".wma", ".opus", ".aiff", ".aif", ".ape", ".mp2", ".ac3",
    ".wv", ".mka", ".ra", ".amr",
}

# target format -> (ffmpeg -f flag, codec flags, default extension, is_lossless)
OUTPUT_FORMATS = {
    "mp3":  ("mp3",  ["-acodec", "libmp3lame"], ".mp3",  False),
    "flac": ("flac", ["-acodec", "flac"],       ".flac", True),
    "ogg":  ("ogg",  ["-acodec", "libvorbis"],  ".ogg",  False),
    "wav":  ("wav",  ["-acodec", "pcm_s16le"],  ".wav",  True),
}

# Valid sample rates and bitrate bounds (kbps) per lossy format
MP3_SAMPLE_RATES = (8000, 11025, 12000, 16000, 22050, 24000, 32000, 44100, 48000)
BITRATE_BOUNDS = {
    "mp3": (32, 320),
    "ogg": (48, 320),
}

BG       = "#1e1e2e"
BG2      = "#2a2a3e"
ACCENT   = "#7c6af7"
ACCENT2  = "#5a4fcf"
FG       = "#cdd6f4"
FG_DIM   = "#6c7086"
GREEN    = "#a6e3a1"
YELLOW   = "#f9e2af"
RED      = "#f38ba8"
ROW_ODD  = "#252535"
ROW_EVEN = "#1e1e2e"


def get_app_dir():
    """Return folder containing the script or frozen .exe (never _MEIPASS)."""
    if getattr(sys, "frozen", False):
        return os.path.dirname(os.path.abspath(sys.executable))
    return os.path.dirname(os.path.abspath(__file__))


def get_ffmpeg_search_dirs():
    """Return ordered list of local directories to search for ffmpeg/ffprobe."""
    portable_dir = os.path.join(get_app_dir(), "ffmpeg")
    local_app = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
    appdata_dir = os.path.join(local_app, APP_NAME, "ffmpeg")
    dirs = [portable_dir]
    if os.path.normcase(os.path.abspath(appdata_dir)) != os.path.normcase(os.path.abspath(portable_dir)):
        dirs.append(appdata_dir)
    return dirs


def get_ffmpeg_download_dir():
    """Return persistent writable directory for downloaded ffmpeg binaries."""
    local_app = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
    return os.path.join(local_app, APP_NAME, "ffmpeg")


def _find_binary(name, sibling_of=None):
    exe_name = name + ".exe" if os.name == "nt" else name
    candidates = []
    if sibling_of:
        candidates.append(os.path.join(os.path.dirname(sibling_of), exe_name))
    for folder in get_ffmpeg_search_dirs():
        candidates.append(os.path.join(folder, exe_name))
    for path in candidates:
        if os.path.isfile(path) and os.path.getsize(path) > 0:
            return path
    found = shutil.which(name)
    if found:
        return found
    return None


def find_ffmpeg():
    return _find_binary("ffmpeg")


def find_ffprobe(ffmpeg_exe=None):
    return _find_binary("ffprobe", sibling_of=ffmpeg_exe)


def download_ffmpeg(progress_cb=None, cancel_event=None):
    """Download and atomically extract both ffmpeg.exe and ffprobe.exe."""
    target_dir = get_ffmpeg_download_dir()
    os.makedirs(target_dir, exist_ok=True)
    zip_path = os.path.join(target_dir, "ffmpeg.zip.tmp")
    tmp_files = [zip_path]

    def _emit(pct):
        if progress_cb:
            progress_cb(pct)

    try:
        _emit(0)
        req = urllib.request.Request(
            FFMPEG_URL,
            headers={"User-Agent": f"{APP_NAME}/{APP_VERSION}"},
        )
        with urllib.request.urlopen(req, timeout=30) as resp:
            total = int(resp.headers.get("Content-Length") or 0)
            downloaded = 0
            last_pct = 0
            with open(zip_path, "wb") as out:
                while True:
                    if cancel_event and cancel_event.is_set():
                        raise InterruptedError("Download cancelled")
                    chunk = resp.read(65536)
                    if not chunk:
                        break
                    out.write(chunk)
                    downloaded += len(chunk)
                    if total > 0:
                        pct = min(95, int(downloaded * 95 / total))
                        if pct != last_pct:
                            last_pct = pct
                            _emit(pct)

        wanted = {"bin/ffmpeg.exe": "ffmpeg.exe", "bin/ffprobe.exe": "ffprobe.exe"}
        extracted = {}
        with zipfile.ZipFile(zip_path, "r") as zf:
            for member in zf.namelist():
                lower = member.lower()
                for suffix, target_name in wanted.items():
                    if lower.endswith(suffix) and target_name not in extracted:
                        dst_final = os.path.join(target_dir, target_name)
                        dst_tmp = dst_final + ".tmp"
                        tmp_files.append(dst_tmp)
                        with zf.open(member) as src, open(dst_tmp, "wb") as dst:
                            shutil.copyfileobj(src, dst)
                        os.replace(dst_tmp, dst_final)
                        extracted[target_name] = dst_final

        if "ffmpeg.exe" not in extracted:
            raise RuntimeError("ffmpeg.exe not found inside downloaded archive")

        _emit(100)
        return extracted["ffmpeg.exe"], extracted.get("ffprobe.exe")
    finally:
        for path in tmp_files:
            if os.path.isfile(path):
                try:
                    os.remove(path)
                except OSError:
                    pass


def probe_file(path, ffprobe_exe=None):
    """Return (bitrate_str, samplerate_str) of the audio stream, or ('?', '?')."""
    ffprobe = ffprobe_exe or find_ffprobe()
    if not ffprobe:
        return ("?", "?")
    cmd = [
        ffprobe, "-v", "quiet",
        "-print_format", "json",
        "-show_format",
        "-show_streams", "-select_streams", "a:0",
        path,
    ]
    try:
        result = subprocess.run(
            cmd,
            capture_output=True,
            timeout=15,
            creationflags=SUBPROCESS_FLAGS,
        )
        if result.returncode != 0 or not result.stdout:
            return ("?", "?")
        data = json.loads(result.stdout.decode("utf-8", errors="replace"))
        streams = data.get("streams", [])
        if not streams:
            return ("?", "?")
        s = streams[0]

        sr = s.get("sample_rate")
        sr_str = f"{int(sr)} Hz" if sr and str(sr).isdigit() else "?"

        br = s.get("bit_rate") or data.get("format", {}).get("bit_rate")
        if br and str(br).isdigit() and int(br) > 0:
            br_kbps = max(1, int(br) // 1000)
            br_str = f"{br_kbps} kbps"
        else:
            br_str = "?"
        return (br_str, sr_str)
    except Exception:
        return ("?", "?")


def resolve_output_params(fmt, br_str="?", sr_str="?"):
    """
    Single source of truth for output codec parameters.
    Clamps bitrate and sample rate to values supported by the target encoder.
    Returns dict with keys: fmt, ffmt, codec_flags, ext, is_lossless, ab, ar,
    to_fmt_label, to_br_label, to_sr_label.
    """
    ffmt, codec_flags, ext, is_lossless = OUTPUT_FORMATS.get(
        fmt, OUTPUT_FORMATS["mp3"]
    )

    # Parse source sample rate
    sr_hz = None
    if sr_str and sr_str != "?":
        try:
            sr_hz = int(sr_str.split()[0])
        except (ValueError, IndexError):
            sr_hz = None

    if sr_hz is None or sr_hz <= 0:
        target_sr = 44100
    elif fmt == "mp3":
        # MP3 only supports specific rates up to 48000 Hz
        clamped = min(sr_hz, MP3_SAMPLE_RATES[-1])
        target_sr = min(MP3_SAMPLE_RATES, key=lambda r: abs(r - clamped))
    elif fmt == "ogg":
        target_sr = max(8000, min(sr_hz, 48000))
    else:
        target_sr = sr_hz

    # Parse and clamp bitrate for lossy formats
    ab = None
    if is_lossless:
        to_br_label = "lossless"
    else:
        min_br, max_br = BITRATE_BOUNDS.get(fmt, (64, 320))
        br_kbps = None
        if br_str and br_str != "?":
            try:
                br_kbps = int(br_str.split()[0])
            except (ValueError, IndexError):
                br_kbps = None
        if br_kbps is None or br_kbps <= 0:
            target_br = 192
        else:
            target_br = max(min_br, min(br_kbps, max_br))
        ab = f"{target_br}k"
        to_br_label = ab

    return {
        "fmt": fmt,
        "ffmt": ffmt,
        "codec_flags": list(codec_flags),
        "ext": ext,
        "is_lossless": is_lossless,
        "ab": ab,
        "ar": str(target_sr),
        "to_fmt_label": fmt.upper(),
        "to_br_label": to_br_label,
        "to_sr_label": f"{target_sr} Hz",
    }


def make_safe_output_path(src_path, output_dir, ext, used_paths):
    """
    Build a collision-free output path that never overwrites src_path
    or another target file from the same batch.
    """
    stem = os.path.splitext(os.path.basename(src_path))[0]
    src_norm = os.path.normcase(os.path.abspath(src_path))

    candidate = os.path.join(output_dir, stem + ext)
    cand_norm = os.path.normcase(os.path.abspath(candidate))
    if cand_norm != src_norm and cand_norm not in used_paths:
        used_paths.add(cand_norm)
        return candidate

    counter = 1
    while True:
        candidate = os.path.join(output_dir, f"{stem}_{counter}{ext}")
        cand_norm = os.path.normcase(os.path.abspath(candidate))
        if cand_norm != src_norm and cand_norm not in used_paths:
            used_paths.add(cand_norm)
            return candidate
        counter += 1


class ConverterApp(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("Audio Converter")
        sw = self.winfo_screenwidth()
        sh = self.winfo_screenheight()
        win_w = min(1280, max(1024, sw - 80))
        win_h = min(900, max(680, sh - 100))
        self.geometry(f"{win_w}x{win_h}")
        self.minsize(1024, 680)
        self.configure(bg=BG)

        self.source_dir = tk.StringVar(value="")
        self.output_dir = tk.StringVar(value="")
        self._files = []
        self._file_meta = {}    # idx -> (bitrate_str, samplerate_str)
        self._file_errors = {}  # idx -> stderr message
        self._converting = False
        self._ffmpeg_exe = None
        self._ffprobe_exe = None
        self._target_fmt = tk.StringVar(value="mp3")

        self._probe_gen = 0
        self._closing = threading.Event()
        self._proc_lock = threading.Lock()
        self._active_proc = None

        self._build_styles()
        self._build_ui()
        self.protocol("WM_DELETE_WINDOW", self._on_close)
        self.after(200, self._init_ffmpeg)

    def _build_styles(self):
        style = ttk.Style(self)
        style.theme_use("clam")
        style.configure(".", background=BG, foreground=FG, font=("Segoe UI", 10))
        style.configure("Treeview", background=BG2, foreground=FG,
                        fieldbackground=BG2, rowheight=32, borderwidth=0,
                        font=("Segoe UI", 10))
        style.configure("Treeview.Heading", background=BG2, foreground=ACCENT,
                        relief="flat", font=("Segoe UI", 10, "bold"))
        style.map("Treeview",
                  background=[("selected", ACCENT2)],
                  foreground=[("selected", FG)])
        style.configure("App.TButton", background=BG2, foreground=FG,
                        borderwidth=1, relief="flat", padding=(12, 6),
                        font=("Segoe UI", 10))
        style.map("App.TButton",
                  background=[("active", ACCENT2), ("disabled", BG)],
                  foreground=[("active", FG), ("disabled", FG_DIM)])
        style.configure("Convert.TButton", background=ACCENT, foreground="#ffffff",
                        borderwidth=0, relief="flat", padding=(20, 8),
                        font=("Segoe UI", 10, "bold"))
        style.map("Convert.TButton",
                  background=[("active", ACCENT2), ("disabled", BG2)],
                  foreground=[("active", "#ffffff"), ("disabled", FG_DIM)])
        style.configure("Green.Horizontal.TProgressbar",
                        troughcolor=BG2,
                        background=GREEN,
                        bordercolor=BG,
                        lightcolor=GREEN,
                        darkcolor=GREEN)

    def _build_ui(self):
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
            top, textvariable=self._target_fmt,
            values=list(OUTPUT_FORMATS.keys()),
            state="readonly", width=7,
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
        ttk.Progressbar(self, variable=self._prog_var, maximum=100,
                        mode="determinate",
                        style="Green.Horizontal.TProgressbar").pack(fill="x")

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
        self._tree.column("status",     width=85,  stretch=False, anchor="center")

        vsb = ttk.Scrollbar(table_frame, orient="vertical",
                            command=self._tree.yview)
        self._tree.configure(yscrollcommand=vsb.set)
        self._tree.pack(side="left", fill="both", expand=True)
        vsb.pack(side="right", fill="y")

        self._tree.tag_configure("odd",      background=ROW_ODD)
        self._tree.tag_configure("even",     background=ROW_EVEN)
        self._tree.tag_configure("progress", foreground=YELLOW)
        self._tree.tag_configure("done",     foreground=GREEN)
        self._tree.tag_configure("error",    foreground=RED)
        self._tree.bind("<Double-1>", self._on_row_double_click)

        bottom_bar = tk.Frame(self, bg=BG)
        bottom_bar.pack(side="bottom", fill="x", pady=4, padx=16)

        self._ffmpeg_var = tk.StringVar(value="Checking ffmpeg...")
        tk.Label(bottom_bar, textvariable=self._ffmpeg_var, bg=BG, fg=FG_DIM,
                 font=("Segoe UI", 8)).pack(side="left")

        tk.Label(bottom_bar, text=f"version {APP_VERSION}", bg=BG, fg=FG_DIM,
                 font=("Segoe UI", 8)).pack(side="right")

    def _safe_after(self, func, *args):
        if not self._closing.is_set():
            try:
                self.after(0, func, *args)
            except tk.TclError:
                pass

    def _on_close(self):
        self._closing.set()
        self._probe_gen += 1
        with self._proc_lock:
            proc = self._active_proc
        if proc and proc.poll() is None:
            try:
                proc.terminate()
                proc.wait(timeout=2)
            except Exception:
                try:
                    proc.kill()
                except Exception:
                    pass
        self.destroy()

    def _init_ffmpeg(self):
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
            threading.Thread(target=self._download_ffmpeg_thread, daemon=True).start()

    def _download_ffmpeg_thread(self):
        try:
            def cb(pct):
                self._safe_after(self._on_download_progress, pct)

            ffmpeg_path, ffprobe_path = download_ffmpeg(
                progress_cb=cb, cancel_event=self._closing
            )
            self._safe_after(self._on_download_success, ffmpeg_path, ffprobe_path)
        except InterruptedError:
            return
        except Exception as e:
            err_msg = str(e)
            self._safe_after(self._on_download_error, err_msg)

    def _on_download_progress(self, pct):
        self._ffmpeg_var.set(f"Downloading ffmpeg... {pct}%")
        self._prog_var.set(pct)

    def _on_download_success(self, ffmpeg_path, ffprobe_path):
        self._ffmpeg_exe = ffmpeg_path
        self._ffprobe_exe = ffprobe_path or find_ffprobe(ffmpeg_path)
        self._ffmpeg_var.set("ffmpeg: " + ffmpeg_path)
        self._prog_var.set(0)
        # Re-probe loaded files if user already picked a folder while downloading
        if self._files and not self._converting:
            self._start_probing()

    def _on_download_error(self, err_msg):
        self._ffmpeg_var.set(f"ffmpeg download failed: {err_msg}")
        self._prog_var.set(0)
        messagebox.showerror(
            "FFmpeg missing",
            "Could not download ffmpeg.\n\nInstall manually:\n"
            f"  winget install ffmpeg\n\nError: {err_msg}",
        )

    def _pick_source(self):
        if self._converting:
            return
        d = filedialog.askdirectory(title="Select source folder (audio files)")
        if not d:
            return
        self.source_dir.set(d)
        self._load_files(d)

    def _pick_output(self):
        if self._converting:
            return
        d = filedialog.askdirectory(title="Select output folder")
        if not d:
            return
        self.output_dir.set(d)

    def _load_files(self, folder):
        try:
            entries = os.listdir(folder)
        except OSError as e:
            messagebox.showerror("Folder error", f"Cannot read folder:\n{e}")
            return

        files = []
        for f in entries:
            full = os.path.join(folder, f)
            if os.path.isfile(full) and os.path.splitext(f)[1].lower() in AUDIO_EXTENSIONS:
                files.append(full)
        self._files = sorted(files)
        self._file_meta = {}
        self._file_errors = {}

        for row in self._tree.get_children():
            self._tree.delete(row)

        for i, path in enumerate(self._files):
            fname = os.path.basename(path)
            ext   = os.path.splitext(fname)[1].lstrip(".").upper()
            tag   = "odd" if i % 2 else "even"
            self._tree.insert("", "end", iid=str(i),
                              values=(fname, ext, "...", "...", "...", "...", "...", "Ready"),
                              tags=(tag,))

        n = len(self._files)
        self._count_var.set(f"{n} file{'s' if n != 1 else ''} found")
        self._status_var.set("Reading file info..." if n else "No audio files found")
        self._prog_var.set(0)
        self._probe_gen += 1
        if n:
            self._start_probing()

    def _start_probing(self):
        self._probe_gen += 1
        gen = self._probe_gen
        files_snapshot = list(self._files)
        ffprobe_exe = self._ffprobe_exe or find_ffprobe(self._ffmpeg_exe)
        self._status_var.set("Reading file info...")
        threading.Thread(
            target=self._probe_all,
            args=(gen, files_snapshot, ffprobe_exe),
            daemon=True,
        ).start()

    def _probe_all(self, gen, files_snapshot, ffprobe_exe):
        """Probe each file in background and update columns if generation matches."""
        for i, path in enumerate(files_snapshot):
            if self._closing.is_set() or gen != self._probe_gen:
                return
            br, sr = probe_file(path, ffprobe_exe=ffprobe_exe)
            if self._closing.is_set() or gen != self._probe_gen:
                return
            self._safe_after(self._update_meta_row, gen, i, br, sr)
        self._safe_after(self._probe_done, gen)

    def _probe_done(self, gen):
        if gen == self._probe_gen and not self._converting:
            self._status_var.set("Ready to convert")

    def _calc_to_params(self, br, sr, fmt):
        p = resolve_output_params(fmt, br, sr)
        return p["to_fmt_label"], p["to_br_label"], p["to_sr_label"]

    def _update_meta_row(self, gen, idx, br, sr):
        if gen != self._probe_gen:
            return
        self._file_meta[idx] = (br, sr)
        iid = str(idx)
        if not self._tree.exists(iid):
            return
        fmt = self._target_fmt.get()
        to_fmt, to_br, to_sr = self._calc_to_params(br, sr, fmt)
        old = self._tree.item(iid, "values")
        self._tree.item(iid, values=(old[0], old[1], br, sr, to_fmt, to_br, to_sr, old[7]))

    def _on_fmt_changed(self, _event=None):
        """Refresh To columns when user changes the output format combobox."""
        if self._converting:
            return
        fmt = self._target_fmt.get()
        for i in range(len(self._files)):
            iid = str(i)
            if not self._tree.exists(iid):
                continue
            br, sr = self._file_meta.get(i, ("?", "?"))
            to_fmt, to_br, to_sr = self._calc_to_params(br, sr, fmt)
            old = self._tree.item(iid, "values")
            self._tree.item(iid, values=(old[0], old[1], old[2], old[3],
                                         to_fmt, to_br, to_sr, old[7]))

    def _on_row_double_click(self, _event=None):
        sel = self._tree.selection()
        if not sel:
            return
        try:
            idx = int(sel[0])
        except ValueError:
            return
        err = self._file_errors.get(idx)
        if err:
            fname = os.path.basename(self._files[idx]) if idx < len(self._files) else sel[0]
            messagebox.showerror(f"Error details: {fname}", err)

    def _set_controls_locked(self, locked):
        btn_state = ["disabled"] if locked else ["!disabled"]
        self._convert_btn.state(btn_state)
        self._src_btn.state(btn_state)
        self._out_btn.state(btn_state)
        self._fmt_combo.configure(state="disabled" if locked else "readonly")

    def _start_conversion(self):
        if self._converting:
            return
        if not self._files:
            messagebox.showwarning("No files",
                                   "Please select a source folder with audio files.")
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
                messagebox.showerror("FFmpeg missing",
                                     "ffmpeg is not available yet.")
                return
            self._ffmpeg_exe = exe

        self._converting = True
        self._file_errors = {}
        self._set_controls_locked(True)

        # Snapshot all Tkinter state on the main thread before spawning worker
        files_snapshot = list(self._files)
        meta_snapshot = dict(self._file_meta)
        fmt_snapshot = self._target_fmt.get()
        ffmpeg_exe = self._ffmpeg_exe

        threading.Thread(
            target=self._convert_thread,
            args=(files_snapshot, meta_snapshot, fmt_snapshot, out_dir, ffmpeg_exe),
            daemon=True,
        ).start()

    def _convert_thread(self, files_snapshot, meta_snapshot, fmt, out_dir, ffmpeg_exe):
        total = len(files_snapshot)
        done = 0
        ok_count = 0
        err_count = 0
        params_sample = resolve_output_params(fmt)
        ext = params_sample["ext"]
        used_paths = set()

        for i, path in enumerate(files_snapshot):
            if self._closing.is_set():
                return
            out_file = make_safe_output_path(path, out_dir, ext, used_paths)
            self._safe_after(self._set_status, i, "Progress")
            br_str, sr_str = meta_snapshot.get(i, ("?", "?"))
            success, err_msg = self._run_ffmpeg(ffmpeg_exe, path, out_file, fmt, br_str, sr_str)
            if self._closing.is_set():
                return
            if success:
                ok_count += 1
                status = "Done"
            else:
                err_count += 1
                status = "Error"
            done += 1
            pct = done * 100 / total
            self._safe_after(self._on_file_converted, i, status, err_msg, pct, done, total)

        self._safe_after(self._conversion_done, ok_count, err_count)

    def _on_file_converted(self, idx, status, err_msg, pct, done, total):
        if err_msg:
            self._file_errors[idx] = err_msg
        self._set_status(idx, status)
        self._prog_var.set(pct)
        self._status_var.set(f"Converting... {done}/{total}")

    def _run_ffmpeg(self, ffmpeg_exe, src, dst, fmt="mp3", br_str="?", sr_str="?"):
        params = resolve_output_params(fmt, br_str, sr_str)
        tmp_dst = dst + ".part"
        cmd = [ffmpeg_exe, "-y", "-i", src, "-vn"]
        if params["ab"]:
            cmd += ["-ab", params["ab"]]
        cmd += ["-ar", params["ar"]] + params["codec_flags"] + ["-f", params["ffmt"], tmp_dst]

        proc = None
        try:
            proc = subprocess.Popen(
                cmd,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.PIPE,
                creationflags=SUBPROCESS_FLAGS,
            )
            with self._proc_lock:
                self._active_proc = proc
            _, stderr_bytes = proc.communicate(timeout=300)
            if proc.returncode == 0 and os.path.isfile(tmp_dst):
                os.replace(tmp_dst, dst)
                return True, ""
            err_text = (stderr_bytes or b"").decode("utf-8", errors="replace").strip()
            lines = [ln for ln in err_text.splitlines() if ln.strip()]
            short_err = "\n".join(lines[-8:]) if lines else f"ffmpeg exited with code {proc.returncode}"
            return False, short_err
        except subprocess.TimeoutExpired:
            if proc:
                proc.kill()
                proc.communicate()
            return False, "Conversion timed out (300s)"
        except Exception as e:
            return False, str(e)
        finally:
            with self._proc_lock:
                if self._active_proc is proc:
                    self._active_proc = None
            if os.path.isfile(tmp_dst):
                try:
                    os.remove(tmp_dst)
                except OSError:
                    pass

    def _set_status(self, idx, status):
        iid = str(idx)
        if not self._tree.exists(iid):
            return
        tags = [t for t in self._tree.item(iid, "tags")
                if t not in ("progress", "done", "error")]
        tags.append(status.lower())
        old = self._tree.item(iid, "values")
        self._tree.item(iid,
                        values=(old[0], old[1], old[2], old[3],
                                old[4], old[5], old[6], status),
                        tags=tags)
        self._tree.see(iid)

    def _conversion_done(self, ok_count, err_count):
        self._converting = False
        self._set_controls_locked(False)
        self._prog_var.set(100)
        if err_count == 0:
            self._status_var.set(f"All done! ({ok_count} converted)")
            messagebox.showinfo("Done!", f"Conversion complete! ({ok_count} files)")
        elif ok_count == 0:
            self._status_var.set(f"Failed ({err_count} errors — double-click row for details)")
            messagebox.showerror(
                "Conversion failed",
                f"All {err_count} files failed.\nDouble-click any Error row to see details.",
            )
        else:
            self._status_var.set(
                f"Finished: {ok_count} done, {err_count} failed (double-click Error row for details)"
            )
            messagebox.showwarning(
                "Completed with errors",
                f"Converted: {ok_count}\nFailed: {err_count}\n\n"
                "Double-click any Error row to see details.",
            )


if __name__ == "__main__":
    app = ConverterApp()
    app.mainloop()
