from concurrent.futures import ThreadPoolExecutor, as_completed
import json
import os
import subprocess
from typing import Callable, Optional

from core.ffmpeg_manager import SUBPROCESS_FLAGS, find_ffprobe
from core.models import AUDIO_EXTENSIONS, AudioItem


def make_audio_item(full_path: str, rel_dir: str = "") -> Optional[AudioItem]:
    """Create an AudioItem if full_path is a supported audio file."""
    if not os.path.isfile(full_path):
        return None
    if os.path.splitext(full_path)[1].lower() not in AUDIO_EXTENSIONS:
        return None
    try:
        size = os.path.getsize(full_path)
    except OSError:
        size = 0
    return AudioItem(src_path=os.path.abspath(full_path), rel_path=rel_dir, size_bytes=size)


def collect_dropped_paths(paths: list[str], recursive: bool = False) -> list[AudioItem]:
    """Collect AudioItems from a mixed list of dropped files and folders."""
    items: list[AudioItem] = []
    for p in paths:
        if os.path.isdir(p):
            items.extend(scan_audio_files(p, recursive=recursive))
        else:
            item = make_audio_item(p)
            if item:
                items.append(item)
    return items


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


def probe_files_parallel(
    items: list[tuple[str, str]],
    ffprobe_exe: Optional[str],
    on_result: Callable[[str, dict], None],
    is_cancelled: Callable[[], bool],
    max_workers: Optional[int] = None,
) -> bool:
    """
    Probe (item_id, path) pairs in parallel using a thread pool.
    Returns True if completed without cancellation.
    """
    if not items:
        return True
    workers = max_workers or max(2, min(8, os.cpu_count() or 4))

    def _task(item_id: str, path: str) -> tuple[str, Optional[dict]]:
        if is_cancelled():
            return item_id, None
        return item_id, probe_audio_file(path, ffprobe_exe=ffprobe_exe)

    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = [pool.submit(_task, item_id, path) for item_id, path in items]
        for fut in as_completed(futures):
            if is_cancelled():
                for pending in futures:
                    pending.cancel()
                return False
            try:
                item_id, meta = fut.result()
            except Exception:
                continue
            if meta is not None and not is_cancelled():
                on_result(item_id, meta)
    return not is_cancelled()
