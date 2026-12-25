"""Offline tests for the unified FFmpeg wrapper."""
import subprocess
import unittest
from pathlib import Path
from unittest.mock import patch

from ai_studio.core.media import utils as mu


class RunFfmpegTests(unittest.TestCase):
    def test_missing_binary_has_readable_error(self):
        with patch.object(mu, "ffmpeg_bin", return_value=""):
            with self.assertRaises(FileNotFoundError) as ctx:
                mu.run_ffmpeg(["-version"])
        self.assertIn("未找到 FFmpeg", str(ctx.exception))

    def test_timeout_is_converted_to_timeout_error(self):
        with patch.object(mu, "ffmpeg_bin", return_value="ffmpeg"), \
             patch.object(mu.subprocess, "run", side_effect=subprocess.TimeoutExpired(["ffmpeg"], 5)):
            with self.assertRaises(TimeoutError):
                mu.run_ffmpeg(["-i", "x.mp4"], timeout=5)

    def test_check_failure_reports_truncated_stderr(self):
        result = subprocess.CompletedProcess(["ffmpeg"], 1, stdout="", stderr="x" * 5000)
        with patch.object(mu, "ffmpeg_bin", return_value="ffmpeg"), \
             patch.object(mu.subprocess, "run", return_value=result):
            with self.assertRaises(subprocess.CalledProcessError) as ctx:
                mu.run_ffmpeg(["-i", "bad.mp4"])
        self.assertEqual(len(ctx.exception.stderr), 2000)


class ConcatSegmentTests(unittest.TestCase):
    def _run(self, native_seconds, frames, target="864:480"):
        import tempfile
        from pathlib import Path

        with tempfile.TemporaryDirectory() as tmp:
            out_dir = Path(tmp)
            (out_dir / "shot_001.mp4").write_bytes(b"x")
            calls = []
            with patch.object(mu, "ffmpeg_bin", return_value="ffmpeg"), \
                 patch.object(mu, "media_dur", return_value=native_seconds), \
                 patch.object(mu, "run_ffmpeg", side_effect=lambda args, **kw: calls.append(args)):
                mu.concat_video_segments([{"shot_id": 1}], [frames], out_dir, out_dir, target)
        return calls[0]

    def test_longer_source_is_truncated_not_retimed(self):
        args = self._run(107 / 24, 96)
        joined = " ".join(args)
        self.assertNotIn("setpts", joined)
        self.assertIn("-frames:v", args)
        self.assertEqual(args[args.index("-frames:v") + 1], "96")

    def test_shorter_source_is_padded_by_freezing_last_frame(self):
        args = self._run(2.0, 96)
        joined = " ".join(args)
        self.assertNotIn("setpts", joined)
        self.assertIn("tpad=stop_mode=clone", joined)

    def test_scale_preserves_aspect_and_pads_to_target(self):
        args = self._run(4.0, 96, (864, 480))
        joined = " ".join(args)
        self.assertIn("force_original_aspect_ratio=decrease", joined)
        self.assertIn("pad=864:480:(ow-iw)/2:(oh-ih)/2", joined)
        self.assertNotIn("scale=864:480,", joined)

    def test_target_resolution_from_workflow(self):
        from ai_studio.core.comfy.runner import target_resolution
        workflows = Path(__file__).resolve().parents[2] / "workflows" / "video"
        self.assertEqual(target_resolution(workflows / "h3_api.json"), (480, 864))
        self.assertEqual(target_resolution(workflows / "h3_api_mv.json"), (864, 480))



class DeliverySizeTests(unittest.TestCase):
    def test_project_override_wins(self):
        with patch.object(mu, "CFG", {"delivery_size": {"comic": [768, 1376]}}):
            got = mu.delivery_size({"delivery_size": [100, 200]}, "comic", Path("x"), (480, 864))
        self.assertEqual(got, (100, 200))

    def test_config_fallback(self):
        with patch.object(mu, "CFG", {"delivery_size": {"comic": [768, 1376], "mv": [1376, 768]}}):
            self.assertEqual(mu.delivery_size({}, "comic", Path("x"), (480, 864)), (768, 1376))
            self.assertEqual(mu.delivery_size({}, "mv", Path("x"), (864, 480)), (1376, 768))

    def test_workflow_fallback(self):
        with patch.object(mu, "CFG", {}):
            self.assertEqual(mu.delivery_size({}, "mv", Path("x"), (864, 480)), (864, 480))


if __name__ == "__main__":
    unittest.main()
