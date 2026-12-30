"""Evidence-only workbench Timeline contract via Node.js."""
from pathlib import Path
import shutil
import os
import sys
import subprocess
import unittest


class StudioTimelineTest(unittest.TestCase):
    @unittest.skipUnless(shutil.which("node"), "optional Node.js test runner unavailable")
    def test_timeline_contracts(self):
        result = subprocess.run(["node", str(Path(__file__).with_suffix(".mjs").resolve())],
                                timeout=60, capture_output=True, text=True, check=False,
                                env={**os.environ, "AI_STUDIO_TEST_PYTHON": sys.executable})
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
