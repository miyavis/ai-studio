"""Repository-level contract for the public module-based command entry points."""
import importlib
from pathlib import Path
import subprocess
import sys
import unittest


ROOT = Path(__file__).resolve().parents[2]
ENTRY_POINTS = ("production", "review_mv", "review_shots", "run_comic", "run_mv", "storyboard")


class CliLayoutTests(unittest.TestCase):
    def test_entry_points_live_only_in_cli_package(self):
        for name in ENTRY_POINTS:
            with self.subTest(name=name):
                self.assertFalse((ROOT / f"{name}.py").exists())
                module = importlib.import_module(f"ai_studio.cli.{name}")
                self.assertEqual(Path(module.__file__).resolve(), ROOT / "src" / "ai_studio" / "cli" / f"{name}.py")
                self.assertTrue(callable(module.main))

    def test_module_commands_can_be_invoked_from_repo_root(self):
        for name in ENTRY_POINTS:
            with self.subTest(name=name):
                # The production commands use a custom parser: pass an invalid
                # option rather than letting them start actual generation.
                pipeline = name in ("run_comic", "run_mv")
                option = "--invalid-cli-option" if pipeline else "--help"
                result = subprocess.run(
                    [sys.executable, "-m", f"ai_studio.cli.{name}", option],
                    cwd=ROOT, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=20,
                )
                self.assertEqual(result.returncode, 1 if pipeline else 0, result.stderr + result.stdout)
                self.assertNotIn("Traceback", result.stderr)
                if pipeline:
                    self.assertIn(f"python -m ai_studio.cli.{name}", result.stdout)
