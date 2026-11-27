import os
import sys
import tempfile
import subprocess
import unittest
from unittest import mock

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

import converter


class TestCriticalFixes(unittest.TestCase):
    def test_app_dir_frozen_uses_executable_not_file(self):
        with mock.patch.object(sys, "frozen", True, create=True), \
             mock.patch.object(sys, "executable", r"C:\Apps\AudioConverter\AudioConverter.exe"):
            self.assertEqual(
                os.path.normcase(converter.get_app_dir()),
                os.path.normcase(r"C:\Apps\AudioConverter"),
            )

    def test_resolve_output_params_clamps_hires_to_mp3(self):
        p = converter.resolve_output_params("mp3", "2800 kbps", "96000 Hz")
        self.assertEqual(p["ab"], "320k")
        self.assertEqual(p["ar"], "48000")
        self.assertEqual(p["to_br_label"], "320k")
        self.assertEqual(p["to_sr_label"], "48000 Hz")

    def test_resolve_output_params_clamps_wav_to_ogg(self):
        p = converter.resolve_output_params("ogg", "1411 kbps", "44100 Hz")
        self.assertEqual(p["ab"], "320k")
        self.assertEqual(p["ar"], "44100")

    def test_resolve_output_params_preserves_hires_lossless(self):
        p = converter.resolve_output_params("flac", "2800 kbps", "96000 Hz")
        self.assertIsNone(p["ab"])
        self.assertEqual(p["ar"], "96000")
        self.assertEqual(p["to_br_label"], "lossless")

    def test_resolve_output_params_unknown_defaults(self):
        p = converter.resolve_output_params("mp3", "?", "?")
        self.assertEqual(p["ab"], "192k")
        self.assertEqual(p["ar"], "44100")

    def test_make_safe_output_path_prevents_self_overwrite_and_collision(self):
        with tempfile.TemporaryDirectory() as tmp:
            src_mp3 = os.path.join(tmp, "track.mp3")
            src_flac = os.path.join(tmp, "track.flac")
            used = set()

            out1 = converter.make_safe_output_path(src_mp3, tmp, ".mp3", used)
            self.assertNotEqual(
                os.path.normcase(os.path.abspath(out1)),
                os.path.normcase(os.path.abspath(src_mp3)),
            )
            self.assertTrue(out1.endswith("track_1.mp3"))

            out2 = converter.make_safe_output_path(src_flac, tmp, ".mp3", used)
            self.assertTrue(out2.endswith("track.mp3"))

            out3 = converter.make_safe_output_path(
                os.path.join(tmp, "track.wav"), tmp, ".mp3", used
            )
            self.assertTrue(out3.endswith("track_2.mp3"))

    def test_real_probe_and_hires_conversion(self):
        ffmpeg = converter.find_ffmpeg()
        ffprobe = converter.find_ffprobe(ffmpeg)
        if not ffmpeg or not ffprobe:
            self.skipTest("ffmpeg/ffprobe not available")

        with tempfile.TemporaryDirectory() as tmp:
            # Synthesize 0.5s 96kHz stereo FLAC (previously crashed mp3 conversion!)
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
                creationflags=converter.SUBPROCESS_FLAGS,
            )

            br, sr = converter.probe_file(src_flac, ffprobe_exe=ffprobe)
            self.assertEqual(sr, "96000 Hz")
            self.assertNotEqual(br, "?", "FLAC format bit_rate must be detected via -show_format")

            # Verify every target format succeeds from 96kHz FLAC
            app = converter.ConverterApp()
            try:
                for fmt in ("mp3", "ogg", "wav", "flac"):
                    params = converter.resolve_output_params(fmt, br, sr)
                    dst = os.path.join(tmp, f"out{params['ext']}")
                    ok, err = app._run_ffmpeg(ffmpeg, src_flac, dst, fmt, br, sr)
                    self.assertTrue(ok, f"Failed converting 96kHz FLAC -> {fmt}: {err}")
                    self.assertTrue(os.path.isfile(dst) and os.path.getsize(dst) > 0)
                    self.assertFalse(os.path.exists(dst + ".part"))

                # Verify directories named like audio files are skipped
                os.makedirs(os.path.join(tmp, "folder_pretending.mp3"))
                app._load_files(tmp)
                basenames = [os.path.basename(p) for p in app._files]
                self.assertNotIn("folder_pretending.mp3", basenames)
                self.assertIn("hires.flac", basenames)
            finally:
                app._on_close()


if __name__ == "__main__":
    unittest.main(verbosity=2)
