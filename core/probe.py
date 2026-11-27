import json
import os
import subprocess
from typing import Optional

from core.ffmpeg_manager import SUBPROCESS_FLAGS, find_ffprobe
from core.models import AUDIO_EXTENSIONS, AudioItem


def scan_audio_files(folder: str, recursive: bool = False) -> list[AudioItem]:
    """Scan folder for supported audio files and return sorted AudioItem list."""
    items: list[AudioItem] = []
    base = os.path.abspath(folder)

    if recursive:
        for root, dirs, files in os.walk(base):
            dirs.sort()
            for f in sorted(files):
                if os.path.splitext(f)[1].lower() in AUDIO_EXTENSIONS:
                    full = os.path.join(root, f)
                    if os.path.isfile(full):
                        rel = os.path.relpath(root, base)
                        rel_dir = "" if rel == "." else rel
                        try:
                            size = os.path.getsize(full)
                        except OSError:
                            size = 0
                        items.append(AudioItem(src_path=full, rel_path=rel_dir, size_bytes=size))
    else:
        for f in sorted(os.listdir(base)):
            full = os.path.join(base, f)
            if os.path.isfile(full) and os.path.splitext(f)[1].lower() in AUDIO_EXTENSIONS:
                try:
                    size = os.path.getsize(full)
                except OSError:
                    size = 0
                items.append(AudioItem(src_path=full, rel_path="", size_bytes=size))

    return items


def probe_audio_file(path: str, ffprobe_exe: Optional[str] = None) -> dict:
    """
    Probe audio file with ffprobe and return metadata dictionary:
    bitrate_kbps, sample_rate_hz, duration_sec, channels, has_cover_art.
    """
    empty = {
        "bitrate_kbps": None,
        "sample_rate_hz": None,
        "duration_sec": None,
        "channels": None,
        "has_cover_art": False,
    }
    ffprobe = ffprobe_exe or find_ffprobe()
    if not ffprobe:
        return empty

    cmd = [
        ffprobe, "-v", "quiet",
        "-print_format", "json",
        "-show_format",
        "-show_streams",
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
            return empty

        data = json.loads(result.stdout.decode("utf-8", errors="replace"))
        streams = data.get("streams", [])
        fmt = data.get("format", {})

        audio_stream = next((s for s in streams if s.get("codec_type") == "audio"), None)
        if not audio_stream:
            return empty

        has_cover = any(
            s.get("codec_type") == "video" and s.get("disposition", {}).get("attached_pic") == 1
            for s in streams
        )

        sr_raw = audio_stream.get("sample_rate")
        sample_rate_hz = int(sr_raw) if sr_raw and str(sr_raw).isdigit() else None

        br_raw = audio_stream.get("bit_rate") or fmt.get("bit_rate")
        bitrate_kbps = None
        if br_raw and str(br_raw).isdigit() and int(br_raw) > 0:
            bitrate_kbps = max(1, int(br_raw) // 1000)

        dur_raw = audio_stream.get("duration") or fmt.get("duration")
        duration_sec = None
        if dur_raw is not None:
            try:
                val = float(dur_raw)
                if val > 0:
                    duration_sec = val
            except (ValueError, TypeError):
                pass

        ch_raw = audio_stream.get("channels")
        channels = int(ch_raw) if isinstance(ch_raw, int) and ch_raw > 0 else None

        return {
            "bitrate_kbps": bitrate_kbps,
            "sample_rate_hz": sample_rate_hz,
            "duration_sec": duration_sec,
            "channels": channels,
            "has_cover_art": has_cover,
        }
    except Exception:
        return empty
