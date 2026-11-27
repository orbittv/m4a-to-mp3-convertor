import os
import subprocess
import threading
from typing import Callable, Optional

from core.ffmpeg_manager import SUBPROCESS_FLAGS
from core.models import AudioItem, ConversionSettings, ResolvedParams, resolve_output_params


class ConversionEngine:
    """Thread-safe ffmpeg runner with active process tracking and atomic output."""

    def __init__(self):
        self._lock = threading.Lock()
        self._active_procs: set[subprocess.Popen] = set()
        self._cancel_event = threading.Event()

    def reset_cancel(self) -> None:
        self._cancel_event.clear()

    @property
    def is_cancelled(self) -> bool:
        return self._cancel_event.is_set()

    def cancel_all(self) -> None:
        """Signal cancellation and terminate all currently running ffmpeg processes."""
        self._cancel_event.set()
        with self._lock:
            procs = list(self._active_procs)
        for proc in procs:
            if proc.poll() is None:
                try:
                    proc.terminate()
                except OSError:
                    pass
        for proc in procs:
            if proc.poll() is None:
                try:
                    proc.wait(timeout=2)
                except Exception:
                    try:
                        proc.kill()
                    except OSError:
                        pass

    def build_command(
        self,
        ffmpeg_exe: str,
        item: AudioItem,
        tmp_dst: str,
        settings: ConversionSettings,
        params: Optional[ResolvedParams] = None,
    ) -> list[str]:
        p = params or resolve_output_params(settings, item.bitrate_kbps, item.sample_rate_hz)
        cmd = [ffmpeg_exe, "-y", "-i", item.src_path, "-vn"]

        if settings.keep_metadata:
            cmd += ["-map_metadata", "0"]
        else:
            cmd += ["-map_metadata", "-1"]

        if p.bitrate_flag:
            cmd += list(p.bitrate_flag)

        cmd += ["-ar", str(p.sample_rate_hz)]
        cmd += list(p.spec.codec_flags)
        cmd += ["-f", p.spec.ffmpeg_format, tmp_dst]
        return cmd

    def convert_file(
        self,
        ffmpeg_exe: str,
        item: AudioItem,
        dst_path: str,
        settings: ConversionSettings,
        progress_cb: Optional[Callable[[float], None]] = None,
    ) -> tuple[bool, str, bool]:
        """
        Convert a single file atomically via a .part temporary file.
        Returns (success, error_message, was_cancelled).
        """
        if self.is_cancelled:
            return False, "", True

        os.makedirs(os.path.dirname(dst_path), exist_ok=True)
        tmp_dst = dst_path + ".part"
        cmd = self.build_command(ffmpeg_exe, item, tmp_dst, settings)

        proc: Optional[subprocess.Popen] = None
        try:
            proc = subprocess.Popen(
                cmd,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.PIPE,
                creationflags=SUBPROCESS_FLAGS,
            )
            with self._lock:
                self._active_procs.add(proc)

            _, stderr_bytes = proc.communicate(timeout=600)

            if self.is_cancelled:
                return False, "", True

            if proc.returncode == 0 and os.path.isfile(tmp_dst):
                os.replace(tmp_dst, dst_path)
                if progress_cb:
                    progress_cb(100.0)
                return True, "", False

            err_text = (stderr_bytes or b"").decode("utf-8", errors="replace").strip()
            lines = [ln for ln in err_text.splitlines() if ln.strip()]
            short_err = "\n".join(lines[-8:]) if lines else f"ffmpeg exited with code {proc.returncode}"
            return False, short_err, False
        except subprocess.TimeoutExpired:
            if proc:
                proc.kill()
                proc.communicate()
            return False, "Conversion timed out (600s)", False
        except Exception as e:
            if self.is_cancelled:
                return False, "", True
            return False, str(e), False
        finally:
            if proc is not None:
                with self._lock:
                    self._active_procs.discard(proc)
            if os.path.isfile(tmp_dst):
                try:
                    os.remove(tmp_dst)
                except OSError:
                    pass
