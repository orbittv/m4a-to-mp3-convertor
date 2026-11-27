# Audio Converter

Modern desktop batch audio converter powered by **FFmpeg** with a Catppuccin Mocha dark UI. Zero third-party Python runtime dependencies — works out of the box from source or as a standalone Windows `.exe`.

## Features

- **18+ input formats:** `m4a`, `aac`, `mp3`, `flac`, `wav`, `ogg`, `oga`, `wma`, `opus`, `aiff`, `aif`, `ape`, `mp2`, `ac3`, `wv`, `mka`, `ra`, `amr`.
- **7 output formats:** `mp3`, `flac`, `ogg`, `opus`, `m4a` (AAC), `alac` (Apple Lossless), `wav`.
- **Smart quality & codec clamping:** `Auto` mode preserves source bitrate and sample rate while clamping to safe encoder limits (e.g. Hi-Res 96 kHz FLAC to 320k / 48 kHz MP3 or 48 kHz Opus without crashing). Also supports manual bitrate presets (`320k`, `256k`, `192k`, `128k`, `96k`, **MP3 VBR V0**) and sample rate overrides (`44100 Hz`, `48000 Hz`).
- **Parallel processing:** multi-threaded metadata probing (`ffprobe`) and batch conversion (`ThreadPoolExecutor`, `Auto` or `1..8` threads).
- **Live progress & instant Stop:** per-track real-time progress via `ffmpeg -progress`, overall progress bar with ETA, clean cancellation without orphan `ffmpeg` processes or leftover `.part` files, and **Retry Failed**.
- **Metadata & artwork:** preserves ID3/Vorbis tags and embedded album cover art (`attached_pic`) for supported formats (`mp3`, `flac`, `m4a`, `alac`).
- **Batch utilities:** recursive subfolder scanning preserving `Artist/Album/` folder structure, conflict handling (`Rename`, `Overwrite`, `Skip existing`), **EBU R128 loudness normalization**, and **Mono** downmix.
- **Interactive UI:** Windows High-DPI support, Drag & Drop files and folders, per-file checkboxes, **Duration** and **Size (`before -> after`)** columns, sorting, live search filter, right-click context menu, error inspection, and automatic config persistence.
- **Portable FFmpeg setup:** checks local `ffmpeg/` beside the app, `%LOCALAPPDATA%\AudioConverter\ffmpeg`, and system `PATH`; automatically downloads both `ffmpeg.exe` and `ffprobe.exe` on first run if missing.

## Running

### From source (Python 3.10+)
```bash
python converter.py
```
Or double-click `run.bat`.

### Running tests
```bash
python -m unittest discover -s tests -v
```

### Building standalone Windows `.exe`
```bash
build.bat
```
Outputs `dist\AudioConverter.exe` (without bundling FFmpeg).
