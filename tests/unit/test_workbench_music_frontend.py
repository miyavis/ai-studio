"""Browser modules exercised in a deterministic DOM double."""

from pathlib import Path
import shutil
import subprocess
import unittest


class WorkbenchMusicFrontendTest(unittest.TestCase):
    @unittest.skipUnless(shutil.which("node"), "requires optional Node.js")
    def test_music_controls_rights_and_exact_approval(self):
        script = Path(__file__).with_suffix(".mjs")
        result = subprocess.run(["node", str(script)], timeout=20, capture_output=True, text=True, check=False)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
