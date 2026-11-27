import os
import sys
import tempfile
import threading
import time
import subprocess
import unittest
from unittest import mock

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from core import config, ffmpeg_manager, models, probe
from core.engine import ConversionEngine, format_eta
from ui.app import ConverterApp


def _make_tone(ffmpeg_exe: str, dst: str, duration: float = 0.6, sr: int = 44100, codec: str = "flac"):
    subprocess.run(
        [
            ffmpeg_exe, "-y", "-f", "lavfi",
            "-i", f"sine=frequency=440:sample_rate={sr}:duration={duration}",
            "-ac", "2", "-c:a", codec, dst,
        ],
        check=True,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        creationflags=ffmpeg_manager.SUBPROCESS_FLAGS,
    )


class TestCoreAndConcurrency(unittest.TestCase):
    def test_app_dir_frozen_uses_executable_not_file(self):
        with mock.patch.object(sys, "frozen", True, create=True), \
             mock.patch.object(sys, "executable", r"C:\Apps\AudioConverter\AudioConverter.exe"):
            self.assertEqual(
                os.path.normcase(ffmpeg_manager.get_app_dir()),
                os.path.normcase(r"C:\Apps\AudioConverter"),
            )

    def test_resolve_output_params_clamping_and_presets(self):
        p = models.resolve_output_params("mp3", 2800, 96000)
        self.assertEqual(p.bitrate_flag, ("-b:a", "320k"))
        self.assertEqual(p.sample_rate_hz, 48000)
        self.assertEqual(p.to_br_label, "320k")
        self.assertEqual(p.to_sr_label, "48000 Hz")

        p_ogg = models.resolve_output_params("ogg", 1411, 96000)
        self.assertEqual(p_ogg.bitrate_flag, ("-b:a", "320k"))
        self.assertEqual(p_ogg.sample_rate_hz, 48000)

        p_flac = models.resolve_output_params("flac", 2800, 96000)
        self.assertIsNone(p_flac.bitrate_flag)
        self.assertEqual(p_flac.sample_rate_hz, 96000)
        self.assertEqual(p_flac.to_br_label, "lossless")

        p_unk = models.resolve_output_params("mp3", None, None)
        self.assertEqual(p_unk.bitrate_flag, ("-b:a", "192k"))
        self.assertEqual(p_unk.sample_rate_hz, 44100)

    def test_format_eta(self):
        self.assertEqual(format_eta(None), "")
        self.assertEqual(format_eta(65), "01:05")
        self.assertEqual(format_eta(3661), "1:01:01")

    def test_make_safe_output_path_policies(self):
        with tempfile.TemporaryDirectory() as tmp:
            src_mp3 = os.path.join(tmp, "track.mp3")
            src_flac = os.path.join(tmp, "track.flac")
            used = set()

            out1, skip1 = models.make_safe_output_path(src_mp3, tmp, ".mp3", used)
            self.assertFalse(skip1)
            self.assertTrue(out1.endswith("track_1.mp3"))

            out2, skip2 = models.make_safe_output_path(src_flac, tmp, ".mp3", used)
            self.assertFalse(skip2)
            self.assertTrue(out2.endswith("track.mp3"))

            with open(out2, "wb") as f:
                f.write(b"existing")
            out3, skip3 = models.make_safe_output_path(
                src_flac, tmp, ".mp3", set(), conflict_policy="skip"
            )
            self.assertTrue(skip3)
            self.assertEqual(out3, out2)

    def test_config_roundtrip(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg_path = os.path.join(tmp, "config.json")
            orig = config.AppConfig(
                source_dir=r"C:\Music",
                output_dir=r"C:\Out",
                target_format="flac",
                max_workers=4,
                window_geometry="1200x800+10+10",
            )
            config.save_config(orig, cfg_path)
            loaded = config.load_config(cfg_path)
            self.assertEqual(loaded.source_dir, orig.source_dir)
            self.assertEqual(loaded.target_format, "flac")
            self.assertEqual(loaded.max_workers, 4)

    def test_parallel_probe_and_batch_with_live_progress(self):
        ffmpeg = ffmpeg_manager.find_ffmpeg()
        ffprobe = ffmpeg_manager.find_ffprobe(ffmpeg)
        if not ffmpeg or not ffprobe:
            self.skipTest("ffmpeg/ffprobe not available")

        with tempfile.TemporaryDirectory() as tmp:
            src_dir = os.path.join(tmp, "src")
            out_dir = os.path.join(tmp, "out")
            os.makedirs(src_dir)
            os.makedirs(out_dir)

            for idx in range(5):
                _make_tone(
                    ffmpeg,
                    os.path.join(src_dir, f"track_{idx}.flac"),
                    duration=1.5,
                    sr=96000 if idx == 0 else 44100,
                )

            items = probe.scan_audio_files(src_dir)
            self.assertEqual(len(items), 5)

            probed_map = {}
            ok_probe = probe.probe_files_parallel(
                [(it.id, it.src_path) for it in items],
                ffprobe_exe=ffprobe,
                on_result=lambda iid, meta: probed_map.__setitem__(iid, meta),
                is_cancelled=lambda: False,
                max_workers=3,
            )
            self.assertTrue(ok_probe)
            self.assertEqual(len(probed_map), 5)
            for it in items:
                m = probed_map[it.id]
                it.bitrate_kbps = m["bitrate_kbps"]
                it.sample_rate_hz = m["sample_rate_hz"]
                it.duration_sec = m["duration_sec"]
                it.probed = True

            progress_events = []
            engine = ConversionEngine()
            settings = models.ConversionSettings(target_format="mp3", max_workers=3)
            summary = engine.run_batch(
                ffmpeg_exe=ffmpeg,
                items=items,
                out_dir=out_dir,
                settings=settings,
                on_item_progress=lambda iid, pct, overall, eta: progress_events.append((iid, pct, overall)),
            )

            self.assertEqual(summary["ok"], 5)
            self.assertEqual(summary["err"], 0)
            self.assertEqual(summary["cancelled"], 0)
            self.assertGreater(len(progress_events), 0, "Expected live -progress events")
            self.assertEqual(engine.active_process_count, 0)
            # Zero leftover .part files
            out_files = os.listdir(out_dir)
            self.assertEqual(len(out_files), 5)
            self.assertFalse(any(f.endswith(".part") for f in out_files))

    def test_cancel_batch_stops_processes_and_cleans_parts(self):
        ffmpeg = ffmpeg_manager.find_ffmpeg()
        if not ffmpeg:
            self.skipTest("ffmpeg not available")

        with tempfile.TemporaryDirectory() as tmp:
            src_dir = os.path.join(tmp, "src")
            out_dir = os.path.join(tmp, "out")
            os.makedirs(src_dir)
            os.makedirs(out_dir)

            # Create 4 long 25-second WAV files so encoding to OGG takes enough time to cancel mid-flight
            items = []
            for idx in range(4):
                p = os.path.join(src_dir, f"long_{idx}.wav")
                _make_tone(ffmpeg, p, duration=25.0, sr=48000, codec="pcm_s16le")
                items.append(models.AudioItem(src_path=p, duration_sec=25.0, sample_rate_hz=48000, probed=True))

            engine = ConversionEngine()
            started = threading.Event()

            def _cancel_once_started(_iid):
                if not started.is_set():
                    started.set()
                    threading.Timer(0.15, engine.cancel_all).start()

            t0 = time.monotonic()
            summary = engine.run_batch(
                ffmpeg_exe=ffmpeg,
                items=items,
                out_dir=out_dir,
                settings=models.ConversionSettings(target_format="ogg", max_workers=2),
                on_item_start=_cancel_once_started,
            )
            dt = time.monotonic() - t0

            self.assertGreater(summary["cancelled"], 0)
            self.assertLess(dt, 5.0, "Cancellation took too long")
            self.assertEqual(engine.active_process_count, 0)
            self.assertFalse(
                any(f.endswith(".part") for f in os.listdir(out_dir)),
                "Leftover .part temp files found after cancellation!",
            )

    def test_ui_instantiation_with_threads_and_stop(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg_path = os.path.join(tmp, "ui_cfg.json")
            app = ConverterApp(config_path=cfg_path)
            try:
                self.assertEqual(app._threads_var.get(), "Auto")
                app._threads_var.set("4")
                self.assertEqual(app._get_requested_workers(), 4)
            finally:
                app._on_close()
            loaded = config.load_config(cfg_path)
            self.assertEqual(loaded.max_workers, 4)


if __name__ == "__main__":
    unittest.main(verbosity=2)
