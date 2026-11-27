import os
import sys
import shutil
import subprocess
import urllib.request
import zipfile
from typing import Callable, Optional

from core.models import APP_NAME, APP_VERSION

SUBPROCESS_FLAGS = getattr(subprocess, "CREATE_NO_WINDOW", 0)

FFMPEG_URL = (
    "https://github.com/BtbN/FFmpeg-Builds/releases/download/latest/"
    "ffmpeg-master-latest-win64-gpl.zip"
)


def get_app_dir() -> str:
    """Return folder containing the entry script or frozen .exe (never _MEIPASS)."""
    if getattr(sys, "frozen", False):
        return os.path.dirname(os.path.abspath(sys.executable))
    # core/ffmpeg_manager.py -> parent is project root
    return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def get_data_dir() -> str:
    """Return persistent per-user writable data directory."""
    local_app = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
    return os.path.join(local_app, APP_NAME)


def get_ffmpeg_download_dir() -> str:
    return os.path.join(get_data_dir(), "ffmpeg")


def get_ffmpeg_search_dirs() -> list[str]:
    portable_dir = os.path.join(get_app_dir(), "ffmpeg")
    appdata_dir = get_ffmpeg_download_dir()
    dirs = [portable_dir]
    if os.path.normcase(os.path.abspath(appdata_dir)) != os.path.normcase(os.path.abspath(portable_dir)):
        dirs.append(appdata_dir)
    return dirs


def _find_binary(name: str, sibling_of: Optional[str] = None) -> Optional[str]:
    exe_name = name + ".exe" if os.name == "nt" else name
    candidates = []
    if sibling_of:
        candidates.append(os.path.join(os.path.dirname(sibling_of), exe_name))
    for folder in get_ffmpeg_search_dirs():
        candidates.append(os.path.join(folder, exe_name))
    for path in candidates:
        if os.path.isfile(path) and os.path.getsize(path) > 0:
            return path
    return shutil.which(name)


def find_ffmpeg() -> Optional[str]:
    return _find_binary("ffmpeg")


def find_ffprobe(ffmpeg_exe: Optional[str] = None) -> Optional[str]:
    return _find_binary("ffprobe", sibling_of=ffmpeg_exe)


def download_ffmpeg(
    progress_cb: Optional[Callable[[int], None]] = None,
    cancel_event=None,
) -> tuple[str, Optional[str]]:
    """Download and atomically extract both ffmpeg.exe and ffprobe.exe."""
    target_dir = get_ffmpeg_download_dir()
    os.makedirs(target_dir, exist_ok=True)
    zip_path = os.path.join(target_dir, "ffmpeg.zip.tmp")
    tmp_files = [zip_path]

    def _emit(pct: int):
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
        extracted: dict[str, str] = {}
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
