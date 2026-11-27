import os
import sys
import tempfile
import subprocess
import unittest
from unittest import mock

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from core import config, ffmpeg_manager, models, probe
from core.engine import ConversionEngine
from ui.app import ConverterApp


class TestModularArchitecture(unittest.TestCase):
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

            # Existing file with skip policy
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
                window_geometry="1200x800+10+10",
            )
            config.save_config(orig, cfg_path)
            loaded = config.load_config(cfg_path)
            self.assertEqual(loaded.source_dir, orig.source_dir)
            self.assertEqual(loaded.output_dir, orig.output_dir)
            self.assertEqual(loaded.target_format, "flac")
            self.assertEqual(loaded.window_geometry, "1200x800+10+10")

    def test_real_probe_engine_and_ui_queue(self):
        ffmpeg = ffmpeg_manager.find_ffmpeg()
        ffprobe = ffmpeg_manager.find_ffprobe(ffmpeg)
        if not ffmpeg or not ffprobe:
            self.skipTest("ffmpeg/ffprobe not available")

        with tempfile.TemporaryDirectory() as tmp:
            src_flac = os.path.join(tmp, "hires.flac")
            subprocess.run(
                [
                    ffmpeg, "-y", "-f", "lavfi",
                    "-i", "sine=frequency=440:sample_rate=96000:duration=0.5",
                    "-ac", "2", "-c:a", "flac", src_flac,
                ],
                check=True,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                creationflags=ffmpeg_manager.SUBPROCESS_FLAGS,
            )

            # Skip fake directory with audio extension
            os.makedirs(os.path.join(tmp, "folder.mp3"))
            items = probe.scan_audio_files(tmp)
            self.assertEqual(len(items), 1)
            item = items[0]

            meta = probe.probe_audio_file(item.src_path, ffprobe_exe=ffprobe)
            self.assertEqual(meta["sample_rate_hz"], 96000)
            self.assertIsNotNone(meta["bitrate_kbps"])
            self.assertIsNotNone(meta["duration_sec"])
            self.assertAlmostEqual(meta["duration_sec"], 0.5, delta=0.15)
            item.bitrate_kbps = meta["bitrate_kbps"]
            item.sample_rate_hz = meta["sample_rate_hz"]
            item.duration_sec = meta["duration_sec"]
            item.probed = True

            engine = ConversionEngine()
            for fmt in ("mp3", "ogg", "wav", "flac"):
                settings = models.ConversionSettings(target_format=fmt)
                ext = models.OUTPUT_FORMATS[fmt].ext
                dst = os.path.join(tmp, f"out{ext}")
                ok, err, cancelled = engine.convert_file(ffmpeg, item, dst, settings)
                self.assertTrue(ok, f"Failed {fmt}: {err}")
                self.assertFalse(cancelled)
                self.assertTrue(os.path.isfile(dst) and os.path.getsize(dst) > 0)
                self.assertFalse(os.path.exists(dst + ".part"))

            # Verify UI instantiates with isolated config and loads folder safely
            cfg_path = os.path.join(tmp, "ui_cfg.json")
            app = ConverterApp(config_path=cfg_path)
            try:
                app._load_files(tmp)
                self.assertEqual(len(app._item_order), 5)  # hires.flac + 4 outputs
                self.assertTrue(all(app._tree.exists(iid) for iid in app._item_order))
            finally:
                app._on_close()
            self.assertTrue(os.path.isfile(cfg_path))


if __name__ == "__main__":
    unittest.main(verbosity=2)
