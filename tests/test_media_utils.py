"""Offline tests for the unified FFmpeg wrapper."""
import subprocess
import unittest
from unittest.mock import patch

from core import media_utils as mu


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


if __name__ == "__main__":
    unittest.main()
