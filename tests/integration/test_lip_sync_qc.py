"""Completely silent/mocked fixtures; never synthesize or queue audio/video media."""
from __future__ import annotations

import hashlib
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from ai_studio.core.production import lip_sync_qc as lip


class MouthEvidenceTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        (self.root / "candidate.mp4").write_bytes(b"receipt-pinned-video-placeholder")
        (self.root / "approved.wav").write_bytes(b"approved-existing-source-placeholder")
        self.video = self.asset("candidate.mp4", kind="video")
        self.audio = self.asset("approved.wav", approved=True)
        self.window = {"video_start": 0, "audio_start": 2, "duration": 5,
                       "speech_windows": [[0.5, 1.2], [1.85, 3.15], [3.8, 4.35]]}
        self.energy = [-19.0 if any(a <= (i + 0.5) / 20 < b for a,b in self.window["speech_windows"])
                       else -60.0 for i in range(100)]
        self.mouth = [0.65 if self.energy[max(0,i - 4)] == -19.0 else 0.03 for i in range(100)]
        self.obs = {"approved": True, "video_sha256": self.video["sha256"],
                    "samples": [[(i + 0.5) / 20, v, 0.96] for i,v in enumerate(self.mouth)]}

    def asset(self, relative, **extra):
        return {"path": relative, "sha256": hashlib.sha256((self.root / relative).read_bytes()).hexdigest(), **extra}

    def inspect(self, **kwargs):
        payload = {"speaker": "hero", "window": self.window, "observations": self.obs}
        payload.update(kwargs)
        with patch.object(lip, "_probe_video", return_value={"width":640,"height":360,"fps":24,"duration":5.0}), \
             patch.object(lip, "_audio_duration", return_value=12.0), \
             patch.object(lip, "_read_audio_db", return_value=self.energy):
            return lip.inspect_lip_sync(self.root, self.video, self.audio, **payload)

    def test_mouth_lags_audio_and_result_is_not_a_semantic_pass(self):
        out = self.inspect()
        self.assertEqual(out["status"], "needs_review", out)
        self.assertEqual(out["measurement_status"], "measured", out)
        self.assertAlmostEqual(out["timing_proxy"]["lag_seconds"], 0.2, places=2)
        self.assertEqual(out["timing_proxy"]["lag_confidence"], "moderate")
        self.assertIn("mouth_activity_late", [x["code"] for x in out["findings"]])
        self.assertTrue(out["review_required"])
        self.assertEqual(out["coverage"]["paired_samples"], 100)

    def test_aligned_measured_samples_no_timing_flags_never_auto_pass(self):
        for i, row in enumerate(self.obs["samples"]):
            row[1] = 0.65 if self.energy[i] == -19.0 else 0.03
        out = self.inspect()
        self.assertEqual(out["status"], "needs_review")
        self.assertEqual(out["timing_proxy"]["lag_seconds"], 0.0)
        self.assertNotIn("mouth_activity_late", [x["code"] for x in out["findings"]])

    def test_quiet_source_has_no_lag(self):
        self.energy = [-90.] * 100
        out = self.inspect()
        self.assertEqual(out["measurement_status"], "manual_only")
        self.assertIsNone(out["timing_proxy"]["lag_seconds"])
        self.assertIn("audio_silent_or_too_quiet", [x["code"] for x in out["findings"]])

    def test_low_confidence_or_missing_observation_has_no_lag(self):
        for row in self.obs["samples"][5:90]:
            row[2] = 0.25
        out = self.inspect()
        self.assertEqual(out["measurement_status"], "manual_only")
        self.assertIsNone(out["timing_proxy"]["lag_seconds"])
        self.assertLess(out["coverage"]["paired_samples"], 25)
        self.assertIn("low_mouth_sample_coverage", [x["code"] for x in out["findings"]])

    def test_wrong_source_pin_never_decodes(self):
        (self.root / "approved.wav").write_bytes(b"changed audio")
        with patch.object(lip, "_probe_video") as call:
            out = lip.inspect_lip_sync(self.root, self.video, self.audio, speaker="hero",
                                       window=self.window, observations=self.obs)
        call.assert_not_called()
        self.assertEqual(out["status"], "blocked")

    def test_asset_swapped_during_read_cannot_return_measured(self):
        def changed(*_):
            (self.root / "approved.wav").write_bytes(b"changed mid-analysis")
            return self.energy
        with patch.object(lip, "_probe_video", return_value={"width":640,"height":360,"fps":24,"duration":5.0}), \
             patch.object(lip, "_audio_duration", return_value=12.0), \
             patch.object(lip, "_read_audio_db", side_effect=changed):
            out = lip.inspect_lip_sync(self.root, self.video, self.audio, speaker="hero",
                                       window=self.window, observations=self.obs)
        self.assertEqual(out["status"], "blocked")
        self.assertIsNone(out["timing_proxy"]["lag_seconds"])

    def test_observations_from_different_candidate_are_blocked(self):
        self.obs["video_sha256"] = "0" * 64
        self.assertEqual(self.inspect()["status"], "blocked")

    def test_invalid_windows_rejected(self):
        for windows in [[[0.5, 3], [2, 4]], [[0, 6]], [[float("nan"), 1]], [[True, 2]]]:
            with self.subTest(windows=windows):
                self.assertEqual(self.inspect(window=dict(self.window, speech_windows=windows))["status"], "blocked")

    def test_short_audio_source_cannot_generate_timing(self):
        out = self.inspect(window=dict(self.window, audio_start=9))
        self.assertEqual(out["status"], "blocked")
        self.assertIn("window", str(out["findings"]).lower())

    def test_voiceover_singing_overlap_or_no_face_never_reads_media(self):
        cases = [{"mode":"singing"}, {"mode":"voiceover"}, {"mode":"none"}, {"overlap":True}, {"observations":None}]
        for kwargs in cases:
            with self.subTest(kwargs=kwargs), patch.object(lip, "_probe_video") as call:
                payload = {"speaker":"hero", "window":self.window, "observations":self.obs} | kwargs
                out = lip.inspect_lip_sync(self.root, self.video, self.audio, **payload)
                self.assertEqual(out["measurement_status"], "manual_only", out)
                self.assertIsNone(out["timing_proxy"]["lag_seconds"])
                call.assert_not_called()

    def test_unapproved_roi_and_wrong_audio_approval_are_blocked(self):
        roi = {"x":0.25,"y":0.4,"width":0.25,"height":0.16,"locked_framing":True}
        self.assertEqual(self.inspect(roi=roi, observations=None)["status"], "blocked")
        self.audio["approved"] = 1
        self.assertEqual(self.inspect()["status"], "blocked")

    def test_roi_flags_guard_motion_not_alignment(self):
        roi = {"x":0.25,"y":0.4,"width":0.25,"height":0.16,"locked_framing":True,"approved":True}
        with patch.object(lip, "_read_roi_activity", return_value=([None] * 100, 96)):
            out = self.inspect(roi=roi, observations=None)
        self.assertEqual(out["measurement_status"], "manual_only")
        self.assertIn("roi_framing_motion", [x["code"] for x in out["findings"]])


    def test_audio_duration_does_not_borrow_a_video_tracks_duration(self):
        from ai_studio.core.production.lip_sync_qc import media
        probe = {"streams":[{"codec_type":"audio"},
                            {"codec_type":"video","duration":"500", "disposition":{"attached_pic":0}}],
                 "format":{"duration":"500"}}
        with patch.object(media, "probe", return_value=probe):
            self.assertIsNone(media.audio_duration(self.root / "approved.m4a"))

    def test_another_voice_or_noisy_track_outside_authored_windows_is_unresolved(self):
        self.energy = [-19 if 0.7 < (i + .5) / 20 < 4.4 else -60 for i in range(100)]
        out = self.inspect()
        self.assertEqual(out["measurement_status"], "manual_only")
        self.assertIsNone(out["timing_proxy"]["lag_seconds"])
        self.assertIn("audio_activity_window_conflict", [x["code"] for x in out["findings"]])

    def test_real_silent_roi_read_supports_nonzero_video_window(self):
        from ai_studio.core.production.lip_sync_qc import media
        import subprocess
        if not media.ffmpeg_bin() or not media.ffprobe_bin():
            self.skipTest("FFmpeg and ffprobe unavailable")
        target = self.root / "roi_silent_visual.mp4"
        frames = []
        for i in range(100):
            frame = bytearray([110] * (128 * 96))
            if i // 10 % 2:
                for y in range(42, 52):
                    frame[y*128+54:y*128+74] = b"\x25" * 20
            frames.append(frame)
        subprocess.run([media.ffmpeg_bin(), "-v", "error", "-nostdin", "-f", "rawvideo",
                        "-pixel_format", "gray", "-video_size", "128x96", "-framerate", "20",
                        "-i", "pipe:0", "-an", "-c:v", "mpeg4", "-pix_fmt", "yuv420p", str(target)],
                       input=b"".join(frames), capture_output=True, check=True, timeout=20)
        streams = media.probe(target, media.VIDEO_FORMATS)["streams"]
        self.assertEqual([s["codec_type"] for s in streams], ["video"])
        meta = media.probe_video(target)
        values, guard = media.read_roi_activity(target, .25, 2.5,
                            {"x":.25,"y":.25,"width":.5,"height":.5},meta)
        self.assertEqual(len(values), 50)
        self.assertGreater(max(x for x in values if x is not None), .03)
        self.assertEqual(guard, 0)
    def test_offscreen_voiceover_suggests_closed_listener_mouths_without_media_read(self):
        with patch.object(lip, "_probe_video") as call:
            result = lip.inspect_lip_sync(self.root, self.video, None, speaker="hero",
                                          window=None, observations=None, mode="voiceover")
        call.assert_not_called()
        self.assertEqual(result["findings"][0]["code"], "no_visible_speech_expected")
        self.assertIn("闭嘴", result["findings"][0]["message"])
    def test_short_valid_dialogue_is_manual_instead_of_a_hard_failure(self):
        with patch.object(lip, "_probe_video") as call:
            out = lip.inspect_lip_sync(self.root, self.video, self.audio, speaker="hero",
                        window={"duration":.6,"speech_windows":[[.1,.55]]}, observations=self.obs)
        call.assert_not_called()
        self.assertEqual((out["status"],out["measurement_status"]),("needs_review","manual_only"))
        self.assertIn("short_analysis_window", [x["code"] for x in out["findings"]])
