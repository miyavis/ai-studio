from __future__ import annotations

import hashlib
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

try:
    from PIL import Image
except ImportError:
    Image = None

from ai_studio.core.production.finish import finish_visual
from ai_studio.core.production.qc import inspect_shot, summarize_qc


def issue(result, code):
    return next(item for item in result["checks"] if item["code"] == code)


@unittest.skipIf(Image is None, "Pillow not installed")
class ProductionQcTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.shot = {"shot_id": 1, "duration": 4}
        self.project = {"production": {"qc": {"width": 100, "height": 100}}}
        self.image = self.root / "render.png"
        Image.new("RGB", (100, 100), (112, 145, 205)).save(self.image)

    def inspect(self, artifacts="render.png", route=None):
        return inspect_shot(self.project, self.shot, self.root, artifacts, route)

    def test_healthy_image_objectively_passes_but_artistry_needs_review(self):
        r = self.inspect()
        self.assertEqual(r["status"], "needs_review")
        self.assertEqual(r["metrics"]["objective_status"], "pass")
        self.assertEqual(issue(r, "visual_review")["status"], "needs_review")
        self.assertEqual(r["artifacts"][0]["path"], "render.png")
        self.assertEqual(r["artifacts"][0]["width"], 100)

    def test_qc_resolution_mismatch_and_black_across_still(self):
        Image.new("RGB", (80, 40), (4, 4, 4)).save(self.image)
        r = self.inspect()
        self.assertEqual(r["status"], "failed")
        self.assertEqual(issue(r, "resolution")["status"], "failed")
        self.assertEqual(issue(r, "aspect")["status"], "failed")
        self.assertEqual(issue(r, "black_frames")["status"], "failed")
        self.assertTrue(r["repair_actions"])

    def test_integrity_sha_missing_corrupt_and_outside(self):
        digest = hashlib.sha256(self.image.read_bytes()).hexdigest()
        self.assertEqual(issue(self.inspect({"path": "render.png", "sha256": digest}), "integrity")["status"], "pass")
        r = self.inspect({"path": "render.png", "sha256": "0" * 64})
        self.assertEqual(r["status"], "blocked")
        self.assertEqual(issue(r, "integrity")["status"], "blocked")
        self.assertEqual(self.inspect("../escape.png")["status"], "blocked")
        self.assertEqual(self.inspect(str(self.image))["status"], "blocked")
        self.assertEqual(self.inspect("missing.png")["status"], "blocked")
        self.image.write_bytes(b"not a valid image")
        self.assertEqual(issue(self.inspect(), "decode")["status"], "failed")

    def test_video_samples_fail_duration_and_warn_about_repeated_frames(self):
        file = self.root / "shot.mp4"
        file.write_bytes(b"mock")
        route = {"timing": {"duration": 3, "fps": 24, "frames": 72}}
        frames = [bytes([100]) * 64 for _ in range(8)]
        with patch("ai_studio.core.production.qc._probe_video", return_value={"width": 100, "height": 100,
                   "duration": 2.0, "fps": 24.0, "audio_streams": 0}), patch(
                       "ai_studio.core.production.qc._sample_video", return_value=frames):
            r = self.inspect("shot.mp4", route)
        self.assertEqual(r["status"], "failed")
        self.assertEqual(issue(r, "duration")["status"], "failed")
        self.assertEqual(issue(r, "repeat_or_freeze")["status"], "needs_review")
        self.assertEqual(issue(r, "lip_sync_review")["status"], "needs_review")
        self.assertNotIn("score", r["metrics"])

    def test_video_flicker_proxy_and_no_detection_claim(self):
        file = self.root / "shot.mp4"
        file.write_bytes(b"mock")
        frames = [bytes([v]) * 64 for v in (80, 170, 80, 170, 80, 170, 80, 170)]
        with patch("ai_studio.core.production.qc._probe_video", return_value={"width": 100, "height": 100,
                    "duration": 4.0, "fps": 24.0, "audio_streams": 0}), patch(
                        "ai_studio.core.production.qc._sample_video", return_value=frames):
            r = self.inspect("shot.mp4")
        self.assertEqual(issue(r, "flicker_proxy")["status"], "needs_review")
        self.assertIn("代理", issue(r, "flicker_proxy")["message"])

    def test_report_uses_observed_metrics_separately_from_estimate(self):
        route = {"estimate": {"gpu_seconds": 6, "cost": 2.5, "currency": "USD"}}
        r = self.inspect({"path": "render.png", "attempts": 2, "wall_seconds": 8, "gpu_seconds": None,
                          "actual_cost": 3, "currency": "USD"}, route)
        missing = inspect_shot(self.project, {"shot_id": 2}, self.root, [])
        result = summarize_qc([r, missing], finished_seconds=30)
        self.assertEqual(result["totals"]["actual"]["gpu_seconds"], None)
        self.assertIsNone(result["totals"]["actual"]["wall_seconds"])
        self.assertIsNone(result["totals"]["actual"]["cost_by_currency"])
        self.assertIsNone(result["totals"]["estimated"]["gpu_seconds"])
        self.assertIsNone(result["per_finished_minute"]["actual_cost_by_currency"])
        self.assertIsNone(result["per_finished_minute"]["estimated_gpu_seconds"])
        self.assertEqual(result["observed_subtotals"]["actual"]["wall_seconds"], 8)
        self.assertEqual(result["observed_subtotals"]["actual"]["cost_by_currency"], {"USD": 3})
        self.assertEqual(result["observed_subtotals"]["estimated"]["gpu_seconds"], 6)
        self.assertEqual(result["coverage"]["actual"]["cost_by_currency"], {"USD": 1})
        self.assertEqual(result["coverage"]["estimated"]["cost_by_currency"], {"USD": 1})
        self.assertEqual(result["coverage"]["total_shots"], 2)
        self.assertEqual(result["objective_pass_rate"], 0.5)
        self.assertEqual(result["release_pass_rate"], 0.0)

    def test_complete_coverage_reports_multi_currency_and_observed_zero(self):
        route = {"estimate": {"gpu_seconds": 6, "cost": 2.5, "currency": "USD"}}
        a = self.inspect({"path": "render.png", "gpu_seconds": 8, "actual_cost": 3, "currency": "USD"}, route)
        b = self.inspect({"path": "render.png", "gpu_seconds": 0, "actual_cost": 0, "currency": "CNY"}, route)
        r = summarize_qc([a, b], finished_seconds=30)
        self.assertEqual(r["totals"]["actual"]["gpu_seconds"], 8)
        self.assertEqual(r["totals"]["actual"]["cost_by_currency"], {"USD": 3, "CNY": 0})
        self.assertEqual(r["per_finished_minute"]["actual_cost_by_currency"], {"USD": 6, "CNY": 0})
        self.assertEqual(r["totals"]["estimated"]["gpu_seconds"], 12)
        self.assertEqual(r["coverage"]["actual"]["gpu_seconds"], 2)

    def test_partial_artifact_coverage_cannot_become_full_shot_cost(self):
        r = self.inspect([{"path": "render.png", "gpu_seconds": 7, "actual_cost": 3, "currency": "USD"}, "render.png"])
        self.assertIsNone(r["metrics"]["actual"]["gpu_seconds"])
        self.assertEqual(r["metrics"]["actual"]["cost_by_currency"], {})
        self.assertEqual(r["metrics"]["actual"]["artifact_coverage"]["cost"], 1)
        result = summarize_qc([r], finished_seconds=30)
        self.assertIsNone(result["totals"]["actual"]["gpu_seconds"])
        self.assertIsNone(result["totals"]["actual"]["cost_by_currency"])
        self.assertEqual(result["observed_subtotals"]["actual"]["cost_by_currency"], {"USD": 3})

    def test_continuity_proxy_only_between_explicit_related_scenes(self):
        Image.new("RGB", (100, 100), (203, 210, 222)).save(self.root / "bright.png")
        Image.new("RGB", (100, 100), (30, 32, 37)).save(self.root / "dim.png")
        dark = inspect_shot({}, {"shot_id": 1, "scene_id": "room"}, self.root, "dim.png")
        bright = inspect_shot({}, {"shot_id": 2, "scene_id": "room"}, self.root, "bright.png")
        change = inspect_shot({}, {"shot_id": 3, "scene_id": "road"}, self.root, "dim.png")
        flags = summarize_qc([dark, bright, change])["continuity_flags"]
        self.assertEqual([(1, 2)], [(flag["from_shot"], flag["to_shot"]) for flag in flags])
        self.assertEqual(flags[0]["status"], "needs_review")

    def test_material_changed_while_measured_is_not_accepted(self):
        self.image.write_bytes(b"initial")

        def decode(path):
            path.write_bytes(b"new data")
            return {"width": 100, "height": 100}, [bytes([120]) * 64]

        with patch("ai_studio.core.production.qc._decode_image", side_effect=decode):
            self.assertEqual(issue(self.inspect(), "integrity")["status"], "blocked")

    def test_finish_image_keeps_original_and_never_overwrites(self):
        original = self.image.read_bytes()
        result = finish_visual(self.root, "render.png", "export/graded.png", width=120, height=80,
                               look="muted")
        self.assertEqual(result["path"], "export/graded.png")
        self.assertEqual(result["audio"], "none")
        with Image.open(self.root / result["path"]) as output:
            self.assertEqual(output.size, (120, 80))
            self.assertEqual(output.getpixel((0, 0)), (0, 0, 0))
        self.assertEqual(self.image.read_bytes(), original)
        with self.assertRaises(FileExistsError):
            finish_visual(self.root, "render.png", "export/graded.png")
        with self.assertRaises(ValueError):
            finish_visual(self.root, "render.png", "../escape.png")
        with self.assertRaises(ValueError):
            finish_visual(self.root, "render.png", "render.png")
        with self.assertRaises(ValueError):
            finish_visual(self.root, "render.png", "out.png", look="eq=brightness=10")

    def test_transparent_pixels_qc_matches_flattened_delivery(self):
        Image.new("RGBA", (100, 100), (255, 255, 255, 0)).save(self.image)
        original = self.image.read_bytes()
        self.assertEqual(issue(self.inspect(), "black_frames")["status"], "failed")
        finish_visual(self.root, "render.png", "flattened.png")
        self.assertEqual(issue(self.inspect("flattened.png"), "black_frames")["status"], "failed")
        self.assertEqual(self.image.read_bytes(), original)

    def test_finish_audio_pass_through_uses_only_explicit_existing_stream_copy(self):
        source = self.root / "input.mp4"
        source.write_bytes(b"mock input")
        arguments = []

        def fake_run(cmd, **kw):
            arguments.append(cmd)
            Path(cmd[-1]).write_bytes(b"mock output")
            return subprocess.CompletedProcess(cmd, 0, b"", b"")

        with patch("ai_studio.core.production.finish.ffmpeg_bin", return_value="ffmpeg"), patch(
            "ai_studio.core.production.finish._probe_video",
            side_effect=[{"audio_streams": 1}, {"audio_streams": 1, "width": 128, "height": 128, "duration": 2}],
        ), patch("ai_studio.core.production.finish.subprocess.run", side_effect=fake_run):
            result = finish_visual(self.root, "input.mp4", "out.mp4", preserve_audio=True)
        self.assertEqual(result["audio"], "source_stream_copy")
        cmd = arguments[0]
        self.assertEqual(cmd[cmd.index("-c:a") + 1], "copy")
        self.assertEqual(cmd.count("-i"), 1)
        self.assertNotIn("-af", cmd)
        self.assertEqual(source.read_bytes(), b"mock input")

    def test_finish_racing_export_does_not_overwrite(self):
        dst = self.root / "out.png"

        def won_race(source, tmp, ext, width, height, look):
            dst.write_bytes(b"concurrent output")
            tmp.write_bytes(b"candidate")
            return {"audio": "none"}

        with patch("ai_studio.core.production.finish._finish_image", side_effect=won_race):
            with self.assertRaises(FileExistsError):
                finish_visual(self.root, "render.png", "out.png")
        self.assertEqual(dst.read_bytes(), b"concurrent output")
        self.assertEqual(list(self.root.glob(".ai-studio-finish-*")), [])

    @unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "FFmpeg+ffprobe required")
    def test_silent_video_real_local_qc_and_finish(self):
        source = self.root / "silent.mp4"
        subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-f", "lavfi", "-i",
                        "testsrc2=size=96x64:rate=12:d=1.5", "-c:v", "libx264",
                        "-pix_fmt", "yuv420p", "-an", str(source)], check=True, timeout=15)
        original = source.read_bytes()
        project = {"production": {"qc": {"width": 96, "height": 64, "sample_count": 5}}}
        r = inspect_shot(project, {"shot_id": 7, "duration": 1.5}, self.root, "silent.mp4")
        self.assertEqual(r["artifacts"][0]["sample_count"], 5)
        self.assertEqual(r["metrics"]["objective_status"], "pass")
        result = finish_visual(self.root, "silent.mp4", "export/out.mp4", width=128, height=128,
                               look="contrast")
        self.assertEqual(result["audio"], "omitted")
        info = inspect_shot({}, {"shot_id": 7, "duration": 1.5}, self.root, result["path"])
        self.assertEqual(info["artifacts"][0]["width"], 128)
        self.assertEqual(info["artifacts"][0]["audio_streams"], 0)
        self.assertEqual(source.read_bytes(), original)


if __name__ == "__main__":
    unittest.main()
