from concurrent.futures import ThreadPoolExecutor, as_completed
import os
import subprocess
import threading
import time
from typing import Callable, Optional

from core.ffmpeg_manager import SUBPROCESS_FLAGS
from core.models import (
    OUTPUT_FORMATS,
    AudioItem,
    ConversionSettings,
    FileStatus,
    ResolvedParams,
    make_safe_output_path,
    resolve_output_params,
)


def default_worker_count() -> int:
    return max(1, min(8, (os.cpu_count() or 4) // 2))


def resolve_worker_count(requested: int) -> int:
    if requested and requested > 0:
        return max(1, min(16, requested))
    return default_worker_count()


def format_eta(seconds: Optional[float]) -> str:
    if seconds is None or seconds < 0 or seconds > 86400 * 7:
        return ""
    total = int(round(seconds))
    hrs, rem = divmod(total, 3600)
    mins, secs = divmod(rem, 60)
    if hrs:
        return f"{hrs}:{mins:02d}:{secs:02d}"
    return f"{mins:02d}:{secs:02d}"


class ConversionEngine:
    """Thread-safe parallel ffmpeg engine with live -progress parsing and instant cancel."""

    def __init__(self):
        self._lock = threading.Lock()
        self._active_procs: set[subprocess.Popen] = set()
        self._cancel_event = threading.Event()

    def reset_cancel(self) -> None:
        self._cancel_event.clear()

    @property
    def is_cancelled(self) -> bool:
        return self._cancel_event.is_set()

    @property
    def active_process_count(self) -> int:
        with self._lock:
            return len(self._active_procs)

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
        enable_progress: bool = True,
    ) -> list[str]:
        p = params or resolve_output_params(settings, item.bitrate_kbps, item.sample_rate_hz)
        cmd = [ffmpeg_exe, "-y", "-hide_banner", "-loglevel", "error"]
        if enable_progress:
            cmd += ["-progress", "pipe:1", "-nostats"]
        cmd += ["-i", item.src_path]

        # Stream mapping: keep embedded album cover art when supported & requested
        keep_art = settings.keep_cover_art and item.has_cover_art and p.spec.supports_cover_art
        if keep_art:
            cmd += ["-map", "0:a:0", "-map", "0:v:0", "-c:v", "copy", "-disposition:v:0", "attached_pic"]
        else:
            cmd += ["-map", "0:a:0", "-vn"]

        if settings.keep_metadata:
            cmd += ["-map_metadata", "0"]
        else:
            cmd += ["-map_metadata", "-1"]

        if settings.normalize_loudness:
            cmd += ["-af", "loudnorm=I=-16:TP=-1.5:LRA=11"]

        if settings.force_mono:
            cmd += ["-ac", "1"]

        if p.bitrate_flag:
            cmd += list(p.bitrate_flag)

        cmd += ["-ar", str(p.sample_rate_hz)]
        cmd += list(p.spec.codec_flags)
        if p.spec.extra_mux_flags:
            cmd += list(p.spec.extra_mux_flags)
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
        Convert a single file atomically via a .part temp file with live progress.
        Returns (success, error_message, was_cancelled).
        """
        if self.is_cancelled:
            return False, "", True

        os.makedirs(os.path.dirname(dst_path), exist_ok=True)
        tmp_dst = dst_path + ".part"
        cmd = self.build_command(ffmpeg_exe, item, tmp_dst, settings, enable_progress=True)

        proc: Optional[subprocess.Popen] = None
        stderr_chunks: list[bytes] = []

        def _drain_stderr(pipe):
            try:
                while True:
                    chunk = pipe.read(4096)
                    if not chunk:
                        break
                    stderr_chunks.append(chunk)
            except Exception:
                pass

        try:
            proc = subprocess.Popen(
                cmd,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                creationflags=SUBPROCESS_FLAGS,
            )
            with self._lock:
                self._active_procs.add(proc)

            stderr_thread = threading.Thread(
                target=_drain_stderr, args=(proc.stderr,), daemon=True
            )
            stderr_thread.start()

            duration = item.duration_sec if (item.duration_sec and item.duration_sec > 0) else None
            last_reported = -1.0

            if proc.stdout is not None:
                for raw_line in proc.stdout:
                    if self.is_cancelled:
                        break
                    line = raw_line.decode("utf-8", errors="replace").strip()
                    if not line or "=" not in line:
                        continue
                    key, val = line.split("=", 1)
                    if key in ("out_time_us", "out_time_ms") and duration:
                        try:
                            us = int(val)
                        except ValueError:
                            continue
                        if us >= 0:
                            pct = min(99.0, max(0.0, (us / 1_000_000.0) / duration * 100.0))
                            if progress_cb and pct - last_reported >= 1.0:
                                last_reported = pct
                                progress_cb(pct)
                    elif key == "progress" and val == "end":
                        if progress_cb and last_reported < 99.0:
                            last_reported = 99.0
                            progress_cb(99.0)

            try:
                proc.wait(timeout=15)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=5)
            stderr_thread.join(timeout=2)

            if self.is_cancelled:
                return False, "", True

            if proc.returncode == 0 and os.path.isfile(tmp_dst):
                os.replace(tmp_dst, dst_path)
                if progress_cb:
                    progress_cb(100.0)
                return True, "", False

            err_text = b"".join(stderr_chunks).decode("utf-8", errors="replace").strip()
            lines = [ln for ln in err_text.splitlines() if ln.strip()]
            short_err = "\n".join(lines[-8:]) if lines else f"ffmpeg exited with code {proc.returncode}"
            return False, short_err, False
        except Exception as e:
            if self.is_cancelled:
                return False, "", True
            return False, str(e), False
        finally:
            if proc is not None:
                for stream in (proc.stdout, proc.stderr):
                    if stream:
                        try:
                            stream.close()
                        except Exception:
                            pass
                with self._lock:
                    self._active_procs.discard(proc)
            if os.path.isfile(tmp_dst):
                try:
                    os.remove(tmp_dst)
                except OSError:
                    pass

    def run_batch(
        self,
        ffmpeg_exe: str,
        items: list[AudioItem],
        out_dir: str,
        settings: ConversionSettings,
        on_item_start: Optional[Callable[[str], None]] = None,
        on_item_progress: Optional[Callable[[str, float, float, Optional[float]], None]] = None,
        on_item_done: Optional[Callable[[str, FileStatus, str, str, Optional[int], float, int, int, Optional[float]], None]] = None,
    ) -> dict:
        """
        Convert a list of items concurrently with pre-resolved safe paths,
        live weighted progress, and ETA calculation.
        """
        self.reset_cancel()
        total = len(items)
        start_time = time.monotonic()
        if total == 0:
            return {"ok": 0, "err": 0, "skipped": 0, "cancelled": 0, "elapsed": 0.0}

        ext = OUTPUT_FORMATS[settings.target_format].ext
        used_paths: set[str] = set()
        planned: list[tuple[AudioItem, str, bool]] = []
        for item in items:
            out_file, should_skip = make_safe_output_path(
                item.src_path, out_dir, ext, used_paths,
                rel_subdir=item.rel_path,
                conflict_policy=settings.conflict_policy,
            )
            planned.append((item, out_file, should_skip))

        progress_lock = threading.Lock()
        per_item_pct: dict[str, float] = {item.id: 0.0 for item in items}
        counts = {"done": 0, "ok": 0, "err": 0, "skipped": 0, "cancelled": 0}

        def _compute_overall_and_eta() -> tuple[float, Optional[float]]:
            overall = sum(per_item_pct.values()) / total
            elapsed = time.monotonic() - start_time
            if overall >= 2.0 and elapsed >= 0.3 and overall < 100.0:
                eta = elapsed * (100.0 - overall) / overall
            else:
                eta = None
            return overall, eta

        # Handle skipped files upfront
        to_convert: list[tuple[AudioItem, str]] = []
        for item, out_file, should_skip in planned:
            if should_skip:
                with progress_lock:
                    per_item_pct[item.id] = 100.0
                    counts["done"] += 1
                    counts["skipped"] += 1
                    overall, eta = _compute_overall_and_eta()
                    done_now = counts["done"]
                if on_item_done:
                    on_item_done(
                        item.id, FileStatus.SKIPPED, "", out_file, None,
                        overall, done_now, total, eta,
                    )
            else:
                to_convert.append((item, out_file))

        workers = resolve_worker_count(settings.max_workers)

        def _worker(item: AudioItem, out_file: str) -> None:
            if self.is_cancelled:
                with progress_lock:
                    counts["done"] += 1
                    counts["cancelled"] += 1
                    overall, eta = _compute_overall_and_eta()
                    done_now = counts["done"]
                if on_item_done:
                    on_item_done(
                        item.id, FileStatus.CANCELLED, "", out_file, None,
                        overall, done_now, total, eta,
                    )
                return

            if on_item_start:
                on_item_start(item.id)

            def _item_prog(pct: float) -> None:
                with progress_lock:
                    per_item_pct[item.id] = pct
                    overall, eta = _compute_overall_and_eta()
                if on_item_progress:
                    on_item_progress(item.id, pct, overall, eta)

            success, err_msg, cancelled = self.convert_file(
                ffmpeg_exe, item, out_file, settings, progress_cb=_item_prog
            )

            with progress_lock:
                counts["done"] += 1
                done_now = counts["done"]
                if cancelled:
                    counts["cancelled"] += 1
                    status = FileStatus.CANCELLED
                    out_size = None
                elif success:
                    per_item_pct[item.id] = 100.0
                    counts["ok"] += 1
                    status = FileStatus.DONE
                    out_size = os.path.getsize(out_file) if os.path.isfile(out_file) else None
                else:
                    per_item_pct[item.id] = 100.0
                    counts["err"] += 1
                    status = FileStatus.ERROR
                    out_size = None
                overall, eta = _compute_overall_and_eta()

            if on_item_done:
                on_item_done(
                    item.id, status, err_msg, out_file, out_size,
                    overall, done_now, total, eta,
                )

        if to_convert:
            with ThreadPoolExecutor(max_workers=workers) as pool:
                futures = [pool.submit(_worker, item, out_file) for item, out_file in to_convert]
                for fut in as_completed(futures):
                    try:
                        fut.result()
                    except Exception:
                        pass

        elapsed = time.monotonic() - start_time
        return {
            "ok": counts["ok"],
            "err": counts["err"],
            "skipped": counts["skipped"],
            "cancelled": counts["cancelled"],
            "elapsed": elapsed,
        }
