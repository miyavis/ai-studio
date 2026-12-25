import hashlib
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from ai_studio.core.production import video_continuity as qc


def gray(value):
    return bytes([value]) * (qc.WIDTH * qc.HEIGHT)


def samples(values, step=1 / 6):
    return [(i * step, gray(value)) for i, value in enumerate(values)]


class TemporalMetricsTests(unittest.TestCase):
    def test_detects_alternation_freeze_and_isolated_cut_in_local_ranges(self):
        for values, code in (
            ([70, 130, 70, 130, 70, 130], "luma_flicker_proxy"),
            ([70] * 8, "freeze_proxy"),
            ([30] * 4 + [170] * 4, "abrupt_transition_proxy"),
        ):
            with self.subTest(code=code):
                data = qc.measure_samples(samples(values), camera_intent="locked")
                flags = [f for f in data["findings"] if f["code"] == code]
                self.assertTrue(flags, data)
                self.assertLess(flags[0]["start_seconds"], flags[0]["end_seconds"])
                self.assertEqual(flags[0]["status"], "needs_review")

    def test_slow_sampling_and_authored_still_dont_claim_flicker_or_freeze(self):
        result = qc.measure_samples(samples([70] * 8), expect_static=True)
        self.assertNotIn("freeze_proxy", [row["code"] for row in result["findings"]])
        result = qc.measure_samples(samples([40, 130] * 4, step=0.75))
        self.assertNotIn("luma_flicker_proxy", [row["code"] for row in result["findings"]])

    def test_invalid_sample_grid_is_blocked(self):
        for entries in ([(0, b"x"), (0.2, gray(60))],
                        [(0.2, gray(60)), (0.1, gray(60))],
                        [(0, gray(60)), (float("nan"), gray(60))]):
            with self.assertRaises(ValueError):
                qc.measure_samples(entries)

    def test_locked_motion_report_requires_repeatable_translation_evidence(self):
        rows = samples([94] * 7)
        with patch.object(qc.analysis, "_global_motion", return_value=[0.06] * (len(rows) - 1)):
            locked = qc.measure_samples(rows, camera_intent="locked")
            handheld = qc.measure_samples(rows, camera_intent="handheld")
        self.assertIn("locked_camera_motion_proxy", [i["code"] for i in locked["findings"]])
        self.assertNotIn("locked_camera_motion_proxy", [i["code"] for i in handheld["findings"]])
        with patch.object(qc.analysis, "_global_motion", return_value=[None] * (len(rows) - 1)):
            data = qc.measure_samples(rows, camera_intent="locked")
        self.assertIsNone(data["metrics"]["global_motion"]["median_frame_diagonal_fraction"])


    def test_installed_cv2_measures_known_synthetic_translation(self):
        try:
            import cv2
            import numpy as np
        except (ImportError, OSError):
            self.skipTest("OpenCV and NumPy are optional for visual translation probes")
        img = np.full((qc.HEIGHT, qc.WIDTH), 50, dtype=np.uint8)
        img[3:15, 5:18] = 170
        img[6:11, 12:29] = 130
        img[14:25, 33:41] = 225
        img[23:32, 18:35] = 160
        frames = [(i / 6, np.roll(img, 3 * i, axis=1).tobytes()) for i in range(5)]
        out = qc.measure_samples(frames, camera_intent="locked")
        motion = out["metrics"]["global_motion"]
        self.assertGreaterEqual(motion["valid_pairs"], 3, out)
        self.assertAlmostEqual(motion["median_frame_diagonal_fraction"], .04, delta=.015)
        self.assertIn("locked_camera_motion_proxy", [f["code"] for f in out["findings"]])


class ContinuityArtifactTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.file = self.root / "current.mp4"
        self.file.write_bytes(b"candidate")
        self.pin = {"path": self.file.name, "sha256": hashlib.sha256(b"candidate").hexdigest()}
        self.meta = {"fps": 24, "duration": 2.0, "width": 96, "height": 54}
        self.frames = samples([80, 81, 82, 83, 84, 85, 86, 87, 88, 89, 90, 90])

    def test_verifies_pin_before_probing_and_checks_candidate_after_decode(self):
        with patch("ai_studio.core.production.qc._probe_video", return_value=self.meta) as probe:
            out = qc.inspect_video_continuity(self.root, dict(self.pin, sha256="0" * 64))
        self.assertEqual(out["status"], "blocked")
        probe.assert_not_called()

        def changed(*args, **kwargs):
            self.file.write_bytes(b"substitution")
            return self.frames
        with patch("ai_studio.core.production.qc._probe_video", return_value=self.meta), patch.object(qc, "_decode_samples", side_effect=changed):
            out = qc.inspect_video_continuity(self.root, self.pin)
        self.assertEqual(out["status"], "blocked")
        self.assertNotIn("metrics", out)

    def test_sample_timestamps_pin_and_manual_review_basis(self):
        with patch("ai_studio.core.production.qc._probe_video", return_value=self.meta), patch.object(qc, "_decode_samples", return_value=self.frames):
            out = qc.inspect_video_continuity(self.root, self.pin)
        self.assertEqual(out["candidate"]["sha256"], self.pin["sha256"])
        self.assertEqual(out["sampling"]["source_fps"], 24)
        self.assertEqual(out["sampling"]["sample_count"], 12)
        self.assertEqual(out["sampling"]["timestamps_seconds"][4], 0.666667)
        self.assertEqual(out["status"], "needs_review")
        self.assertFalse(out["automatic"])
        self.assertFalse(out["identity_verified"])

    def test_previous_endpoint_is_advisory_and_pinned(self):
        prev = self.root / "previous.mp4"
        prev.write_bytes(b"previous")
        prior = {"path": prev.name, "sha256": hashlib.sha256(b"previous").hexdigest()}
        with patch("ai_studio.core.production.qc._probe_video", return_value=self.meta), patch.object(qc, "_decode_samples", return_value=self.frames), patch.object(qc, "_decode_tail", return_value=(1.95, gray(190))):
            out = qc.inspect_video_continuity(self.root, self.pin, previous=prior, expected_cut=True)
        self.assertEqual(out["transition"]["previous"]["sha256"], prior["sha256"])
        self.assertEqual(out["transition"]["previous_time_seconds"], 1.95)
        self.assertGreater(out["transition"]["luma_delta_normalized"], 0.4)
        self.assertNotIn("cross_shot_lighting_proxy", [r["code"] for r in out["findings"]])

    def test_few_actual_samples_stays_inconclusive(self):
        with patch("ai_studio.core.production.qc._probe_video", return_value=self.meta), patch.object(qc, "_decode_samples", return_value=self.frames[:1]):
            out = qc.inspect_video_continuity(self.root, self.pin)
        self.assertEqual(out["status"], "needs_review")
        self.assertIn("insufficient_samples", [m["code"] for m in out["findings"]])

    def test_real_silent_visual_frames_keep_exact_pts_and_endpoints(self):
        import subprocess
        from ai_studio.core.media.utils import ffmpeg_bin, ffprobe_bin

        ffmpeg = ffmpeg_bin()
        if not ffmpeg or not ffprobe_bin():
            self.skipTest("FFmpeg and ffprobe required for existing silent visual fixture QC")

        def clip(name, values):
            path = self.root / name
            subprocess.run([ffmpeg, "-nostdin", "-v", "error", "-f", "rawvideo", "-pixel_format", "gray",
                            "-video_size", f"{qc.WIDTH}x{qc.HEIGHT}", "-framerate", "24", "-i", "pipe:0",
                            "-an", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-y", str(path)],
                           input=b"".join(gray(v) for v in values), check=True, capture_output=True, timeout=15)
            return {"path": name, "sha256": hashlib.sha256(path.read_bytes()).hexdigest()}

        current = clip("frames.mp4", [48] * 16 + [180] * 32)
        prior = clip("prior.mp4", [60] * 20 + [170] * 28)
        out = qc.inspect_video_continuity(self.root, current, previous=prior, camera_intent="locked")
        self.assertEqual(out["status"], "needs_review", out)
        self.assertEqual(out["sampling"]["sample_count"], 12, out)
        self.assertAlmostEqual(out["sampling"]["timestamps_seconds"][3], 0.5, places=5)
        self.assertEqual(out["transition"]["status"], "needs_review", out)
        self.assertAlmostEqual(out["transition"]["previous_time_seconds"], 47 / 24, places=5)
        self.assertGreater(out["transition"]["luma_delta_normalized"], 0.4)
        self.assertIn("abrupt_transition_proxy", [m["code"] for m in out["findings"]])
        self.assertIn("cross_shot_lighting_proxy", [m["code"] for m in out["findings"]])
