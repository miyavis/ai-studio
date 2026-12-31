"""Workbench JavaScript integration in a deterministic, browser-free DOM double."""

from pathlib import Path
import shutil
import subprocess
import unittest


class WorkbenchFrontendTest(unittest.TestCase):
    @unittest.skipUnless(shutil.which("node"), "optional Node.js test runner unavailable")
    def test_shot_navigation_and_previews(self):
        script = Path(__file__).with_name("test_workbench_shots.mjs").resolve()
        result = subprocess.run(
            ["node", str(script)], capture_output=True, text=True, timeout=20, check=False
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    @unittest.skipUnless(shutil.which("node"), "optional Node.js test runner unavailable")
    def test_frontend_contracts(self):
        script = Path(__file__).with_suffix(".mjs").resolve()
        result = subprocess.run(
            ["node", str(script)], capture_output=True, text=True, timeout=20, check=False
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    @unittest.skipUnless(shutil.which("node"), "optional Node.js test runner unavailable")
    def test_legacy_operator_query_remains_read_only(self):
        script = Path(__file__).with_suffix(".mjs").resolve()
        result = subprocess.run(
            ["node", str(script), "--legacy-operator-query"], capture_output=True, text=True, timeout=20, check=False
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    @unittest.skipUnless(shutil.which("node"), "optional Node.js test runner unavailable")
    def test_display_hierarchy(self):
        script = Path(__file__).with_name("test_studio_display_hierarchy.mjs").resolve()
        result = subprocess.run(
            ["node", str(script)], capture_output=True, text=True, timeout=20, check=False
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
