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


def _make_mp3_with_cover(ffmpeg_exe: str, dst: str, duration: float = 0.6):
    """Generate an MP3 containing both audio, ID3 metadata, and an embedded cover image."""
    subprocess.run(
        [
            ffmpeg_exe, "-y",
            "-f", "lavfi", "-i", f"sine=frequency=440:sample_rate=44100:duration={duration}",
            "-f", "lavfi", "-i", "color=c=purple:s=64x64:d=1",
            "-frames:v", "1",
            "-map", "0:a:0", "-map", "1:v:0",
            "-c:a", "libmp3lame", "-b:a", "192k",
            "-c:v", "mjpeg", "-disposition:v:0", "attached_pic",
            "-id3v2_version", "3",
            "-metadata", "title=TestTrack",
            "-metadata", "artist=TestArtist",
            dst,
        ],
        check=True,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        creationflags=ffmpeg_manager.SUBPROCESS_FLAGS,
    )


class TestAudioConverterSuite(unittest.TestCase):
    def test_app_dir_frozen_uses_executable_not_file(self):
        with mock.patch.object(sys, "frozen", True, create=True), \
             mock.patch.object(sys, "executable", r"C:\Apps\AudioConverter\AudioConverter.exe"):
            self.assertEqual(
                os.path.normcase(ffmpeg_manager.get_app_dir()),
                os.path.normcase(r"C:\Apps\AudioConverter"),
            )

    def test_resolve_output_params_all_formats_and_presets(self):
        p = models.resolve_output_params("mp3", 2800, 96000)
        self.assertEqual(p.bitrate_flag, ("-b:a", "320k"))
        self.assertEqual(p.sample_rate_hz, 48000)

        # Opus must snap 44100 Hz UP to 48000 Hz (not down to 24000!)
        p_opus = models.resolve_output_params("opus", 1411, 44100)
        self.assertEqual(p_opus.sample_rate_hz, 48000)
        self.assertEqual(p_opus.bitrate_flag, ("-b:a", "256k"))

        # MP3 VBR V0 preset
        p_vbr = models.resolve_output_params(
            models.ConversionSettings(target_format="mp3", bitrate_mode="vbr0"),
            320, 44100,
        )
        self.assertEqual(p_vbr.bitrate_flag, ("-q:a", "0"))
        self.assertEqual(p_vbr.to_br_label, "VBR V0")

        # ALAC lossless
        p_alac = models.resolve_output_params("alac", 1411, 96000)
        self.assertIsNone(p_alac.bitrate_flag)
        self.assertEqual(p_alac.to_br_label, "lossless")
        self.assertEqual(p_alac.sample_rate_hz, 96000)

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
                target_format="opus",
                bitrate_mode="vbr0",
                sample_rate_mode="48000",
                include_subfolders=True,
                conflict_policy="skip",
                normalize_loudness=True,
                force_mono=True,
                max_workers=4,
            )
            config.save_config(orig, cfg_path)
            loaded = config.load_config(cfg_path)
            self.assertEqual(loaded.target_format, "opus")
            self.assertEqual(loaded.bitrate_mode, "vbr0")
            self.assertEqual(loaded.sample_rate_mode, "48000")
            self.assertTrue(loaded.include_subfolders)
            self.assertEqual(loaded.conflict_policy, "skip")
            self.assertTrue(loaded.normalize_loudness)
            self.assertTrue(loaded.force_mono)
            self.assertEqual(loaded.max_workers, 4)

    def test_all_seven_formats_cover_art_and_filters(self):
        ffmpeg = ffmpeg_manager.find_ffmpeg()
        ffprobe = ffmpeg_manager.find_ffprobe(ffmpeg)
        if not ffmpeg or not ffprobe:
            self.skipTest("ffmpeg/ffprobe not available")

        with tempfile.TemporaryDirectory() as tmp:
            src_mp3 = os.path.join(tmp, "cover_song.mp3")
            _make_mp3_with_cover(ffmpeg, src_mp3, duration=0.8)

            meta = probe.probe_audio_file(src_mp3, ffprobe_exe=ffprobe)
            self.assertTrue(meta["has_cover_art"], "Expected attached_pic cover art detection")

            item = models.AudioItem(
                src_path=src_mp3,
                bitrate_kbps=meta["bitrate_kbps"],
                sample_rate_hz=meta["sample_rate_hz"],
                duration_sec=meta["duration_sec"],
                channels=meta["channels"],
                has_cover_art=meta["has_cover_art"],
                probed=True,
            )

            engine = ConversionEngine()
            for fmt_key, spec in models.OUTPUT_FORMATS.items():
                settings = models.ConversionSettings(
                    target_format=fmt_key,
                    bitrate_mode="vbr0" if fmt_key == "mp3" else "auto",
                    keep_metadata=True,
                    keep_cover_art=True,
                )
                dst = os.path.join(tmp, f"out_{fmt_key}{spec.ext}")
                ok, err, cancelled = engine.convert_file(ffmpeg, item, dst, settings)
                self.assertTrue(ok, f"Conversion to {fmt_key} failed: {err}")
                self.assertFalse(cancelled)
                out_meta = probe.probe_audio_file(dst, ffprobe_exe=ffprobe)
                self.assertIsNotNone(out_meta["sample_rate_hz"])
                if spec.supports_cover_art:
                    self.assertTrue(
                        out_meta["has_cover_art"],
                        f"Cover art was lost when converting to {fmt_key}",
                    )

            # Test loudnorm + mono filter
            mono_dst = os.path.join(tmp, "mono_norm.mp3")
            mono_settings = models.ConversionSettings(
                target_format="mp3",
                bitrate_mode="128k",
                sample_rate_mode="48000",
                normalize_loudness=True,
                force_mono=True,
            )
            ok, err, _ = engine.convert_file(ffmpeg, item, mono_dst, mono_settings)
            self.assertTrue(ok, f"Loudnorm+mono failed: {err}")
            mono_meta = probe.probe_audio_file(mono_dst, ffprobe_exe=ffprobe)
            self.assertEqual(mono_meta["channels"], 1)
            self.assertEqual(mono_meta["sample_rate_hz"], 48000)

    def test_recursive_subfolders_hierarchy_and_skip_policy(self):
        ffmpeg = ffmpeg_manager.find_ffmpeg()
        if not ffmpeg:
            self.skipTest("ffmpeg not available")

        with tempfile.TemporaryDirectory() as tmp:
            src_root = os.path.join(tmp, "library")
            album_dir = os.path.join(src_root, "ArtistA", "Album1")
            out_root = os.path.join(tmp, "out")
            os.makedirs(album_dir)
            os.makedirs(out_root)

            _make_tone(ffmpeg, os.path.join(src_root, "root.flac"), duration=0.4)
            _make_tone(ffmpeg, os.path.join(album_dir, "nested.flac"), duration=0.4)

            flat = probe.scan_audio_files(src_root, recursive=False)
            self.assertEqual(len(flat), 1)

            rec = probe.scan_audio_files(src_root, recursive=True)
            self.assertEqual(len(rec), 2)

            engine = ConversionEngine()
            settings = models.ConversionSettings(
                target_format="opus",
                include_subfolders=True,
                conflict_policy="skip",
                max_workers=2,
            )
            s1 = engine.run_batch(ffmpeg, rec, out_root, settings)
            self.assertEqual(s1["ok"], 2)
            self.assertTrue(os.path.isfile(os.path.join(out_root, "root.opus")))
            self.assertTrue(os.path.isfile(os.path.join(out_root, "ArtistA", "Album1", "nested.opus")))

            # Second run with policy="skip" should skip both existing files
            s2 = engine.run_batch(ffmpeg, rec, out_root, settings)
            self.assertEqual(s2["skipped"], 2)
            self.assertEqual(s2["ok"], 0)

    def test_cancel_batch_stops_processes_and_cleans_parts(self):
        ffmpeg = ffmpeg_manager.find_ffmpeg()
        if not ffmpeg:
            self.skipTest("ffmpeg not available")

        with tempfile.TemporaryDirectory() as tmp:
            src_dir = os.path.join(tmp, "src")
            out_dir = os.path.join(tmp, "out")
            os.makedirs(src_dir)
            os.makedirs(out_dir)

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
            self.assertLess(dt, 5.0)
            self.assertEqual(engine.active_process_count, 0)
            self.assertFalse(any(f.endswith(".part") for f in os.listdir(out_dir)))

    def test_ui_persists_all_options(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg_path = os.path.join(tmp, "ui_cfg.json")
            app = ConverterApp(config_path=cfg_path)
            try:
                app._target_fmt.set("opus")
                app._bitrate_var.set("256k")
                app._samplerate_var.set("48000 Hz")
                app._conflict_var.set("Skip existing")
                app._threads_var.set("4")
                app._subfolders_var.set(True)
                app._loudnorm_var.set(True)
                app._mono_var.set(True)
            finally:
                app._on_close()
            loaded = config.load_config(cfg_path)
            self.assertEqual(loaded.target_format, "opus")
            self.assertEqual(loaded.bitrate_mode, "256k")
            self.assertEqual(loaded.sample_rate_mode, "48000")
            self.assertEqual(loaded.conflict_policy, "skip")
            self.assertEqual(loaded.max_workers, 4)
            self.assertTrue(loaded.include_subfolders)
            self.assertTrue(loaded.normalize_loudness)
            self.assertTrue(loaded.force_mono)

    def test_ui_icon_dnd_sort_filter_and_selection(self):
        ffmpeg = ffmpeg_manager.find_ffmpeg()
        if not ffmpeg:
            self.skipTest("ffmpeg not available")

        ico_path = os.path.join(PROJECT_ROOT, "assets", "icon.ico")
        self.assertTrue(os.path.isfile(ico_path) and os.path.getsize(ico_path) > 100)

        with tempfile.TemporaryDirectory() as tmp:
            f1 = os.path.join(tmp, "alpha.flac")
            f2 = os.path.join(tmp, "zeta.wav")
            _make_tone(ffmpeg, f1, duration=0.4, codec="flac")
            _make_tone(ffmpeg, f2, duration=0.6, codec="pcm_s16le")

            cfg_path = os.path.join(tmp, "ui_cfg.json")
            app = ConverterApp(config_path=cfg_path, enable_dnd=True)
            try:
                app.update()
                if app._dnd:
                    app._dnd.attach()
                app._on_files_dropped([f1, f2])
                # Duplicate drop must be ignored
                app._on_files_dropped([f1])
                self.assertEqual(len(app._item_order), 2)
                self.assertTrue(app.output_dir.get().endswith("converted"))

                # Sort descending by name -> zeta first
                app._sort_by("name")
                app._sort_by("name")
                first_item = app._items[app._item_order[0]]
                self.assertEqual(first_item.filename, "zeta.wav")

                # Filter by 'alpha' -> 1 visible row
                app._search_var.set("alpha")
                self.assertEqual(len(app._tree.get_children()), 1)
                app._search_var.set("")
                self.assertEqual(len(app._tree.get_children()), 2)

                # Toggle select all -> 0/2 selected -> toggle back -> 2/2
                app._toggle_select_all()
                self.assertEqual(app._count_var.get(), "0/2 selected")
                app._toggle_select_all()
                self.assertEqual(app._count_var.get(), "2/2 selected")

                # Size savings display
                it = app._items[app._item_order[0]]
                it.status = models.FileStatus.DONE
                it.out_size_bytes = 10240
                self.assertIn("->", it.size_label)
            finally:
                app._on_close()


if __name__ == "__main__":
    unittest.main(verbosity=2)
