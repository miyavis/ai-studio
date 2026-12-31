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


class WorkflowResolutionTests(unittest.TestCase):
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
