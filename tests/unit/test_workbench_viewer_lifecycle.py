"""Workbench viewer state and refresh regression contracts."""
from pathlib import Path
import shutil
import subprocess
import unittest


@unittest.skipUnless(shutil.which("node"), "optional Node.js test runner unavailable")
class WorkbenchViewerLifecycleTest(unittest.TestCase):
    def test_viewer_lifecycle(self):
        result = subprocess.run(
            ["node", str(Path(__file__).with_suffix(".mjs"))],
            capture_output=True, text=True, timeout=20, check=False,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
