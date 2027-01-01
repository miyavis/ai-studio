"""Temporary, offline fixtures for final-mix near-silence measurements."""
import math
from pathlib import Path
import struct
import tempfile
import unittest
from unittest.mock import patch
import wave

from ai_studio.core.media.utils import ffmpeg_bin, run_ffmpeg
from ai_studio.core.production.audience_audio import _intervals, analyze_audio


class AudienceAudioTests(unittest.TestCase):
    def test_filter_class_and_generated_instance_logs(self):
        for prefix in ("silencedetect", "Parsed_silencedetect_3"):
            with self.subTest(prefix=prefix):
                log = (f"[{prefix} @ 0xabc] silence_start: 0\n"
                       f"[{prefix} @ 0xabc] silence_end: 2 | silence_duration: 2\n")
                self.assertEqual(_intervals(log, 2), [{"start": 0, "end": 2}])
        with self.assertRaises(ValueError):
            _intervals("[unknown @ 0xabc] silence_start: 0\n", 2)

    def test_unavailable_reports_fixed_reason_without_raw_error(self):
        for error, expected in [(FileNotFoundError("private path"), "ffmpeg_unavailable"),
                                (TimeoutError("private path"), "audio_timeout"),
                                (OSError("private path"), "audio_decode_failed")]:
            with self.subTest(error=error), patch(
                "ai_studio.core.production.audience_audio.run_ffmpeg", side_effect=error
            ):
                self.assertEqual(analyze_audio(Path("final.mp4"), duration=2.0), {
                    "status": "unavailable", "intervals": [], "reason": expected,
                })

    def test_invalid_duration_does_not_run_decoder(self):
        with patch("ai_studio.core.production.audience_audio.run_ffmpeg") as run:
            for duration in [0, -1, float("nan"), float("inf"), 3601, True]:
                with self.subTest(duration=duration):
                    self.assertEqual(analyze_audio(Path("final.mp4"), duration=duration)["status"],
                                     "unavailable")
            run.assert_not_called()


@unittest.skipUnless(ffmpeg_bin(), "FFmpeg required")
class RealAudienceAudioTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)

    def _fixture(self, *, sections=None, name="final.mp4", duration=4):
        path = self.root / name
        args = ["-nostdin", "-v", "error", "-f", "lavfi", "-i",
                f"color=c=black:s=32x32:r=12:d={duration}"]
        if sections is None:
            args += ["-an"]
        else:
            wav = path.with_suffix(".wav")
            rate = 16000
            frames = bytearray()
            for length, left, right in sections:
                for i in range(round(length * rate)):
                    tone = 6000 * math.sin(2 * math.pi * 440 * i / rate)
                    frames.extend(struct.pack("<hh", round(left * tone), round(right * tone)))
            with wave.open(str(wav), "wb") as sound:
                sound.setparams((2, 2, rate, 0, "NONE", "not compressed"))
                sound.writeframes(frames)
            args += ["-i", str(wav), "-c:a", "aac"]
        run_ffmpeg([*args, "-c:v", "libx264", "-pix_fmt", "yuv420p", str(path)], timeout=15)
        return path

    def test_detects_only_sustained_quiet_on_both_channels(self):
        # The opposite-phase and single-active-channel sections are each audible.
        path = self._fixture(sections=[(1, 1, -1), (1.4, 0, 0), (.4, 1, 0),
                                      (.2, 0, 0), (1, 0, 1)])
        original = path.read_bytes()
        report = analyze_audio(path, duration=4.0)
        self.assertEqual(report["status"], "measured", report)
        self.assertEqual(len(report["intervals"]), 1)
        interval = report["intervals"][0]
        self.assertAlmostEqual(interval["start"], 1.0, delta=.08)
        self.assertAlmostEqual(interval["end"], 2.4, delta=.08)
        self.assertEqual(path.read_bytes(), original)

    def test_silent_track_differs_from_absent_audio_track(self):
        silent = self._fixture(sections=[(4, 0, 0)])
        no_track = self._fixture(name="without-audio.mp4")
        self.assertEqual(analyze_audio(silent, duration=4), {
            "status": "measured", "intervals": [{"start": 0.0, "end": 4.0}],
        })
        self.assertEqual(analyze_audio(no_track, duration=4), {
            "status": "unavailable", "intervals": [], "reason": "no_audio_stream",
        })

    def test_short_mix_has_silent_tail(self):
        path = self._fixture(sections=[(2, 1, 1)])
        report = analyze_audio(path, duration=4.0)
        self.assertEqual(report["status"], "measured", report)
        self.assertEqual(len(report["intervals"]), 1)
        self.assertAlmostEqual(report["intervals"][0]["start"], 2.0, delta=.08)
        self.assertEqual(report["intervals"][0]["end"], 4.0)

    def test_near_silence_and_audible_mix(self):
        quiet = self._fixture(sections=[(4, .005, -.005)])
        audible = self._fixture(name="audible.mp4", sections=[(4, 1, -1)])
        self.assertEqual(analyze_audio(quiet, duration=4), {
            "status": "measured", "intervals": [{"start": 0.0, "end": 4.0}],
        })
        self.assertEqual(analyze_audio(audible, duration=4), {
            "status": "measured", "intervals": [],
        })

    def test_invalid_mp4_is_unavailable(self):
        path = self.root / "invalid.mp4"
        path.write_bytes(b"invalid MP4")
        self.assertEqual(analyze_audio(path, duration=4.0), {
            "status": "unavailable", "intervals": [], "reason": "audio_decode_failed",
        })


if __name__ == "__main__":
    unittest.main()
