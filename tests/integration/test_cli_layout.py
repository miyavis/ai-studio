"""Repository-level contract for the public module-based command entry points."""
import importlib
import io
from contextlib import redirect_stdout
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

    def test_production_help_groups_common_and_advanced_without_losing_commands(self):
        from ai_studio.cli.production import main

        # All supported command names remain discoverable, and each keeps its
        # own detailed help. No media work may start just to display help.
        expected = (
            "status", "authorize", "run", "resume", "run-status", "decide", "revoke", "init",
            "advance", "compose", "reopen", "take-plan", "take-prepare", "take-stage",
            "take-review", "take-import", "adopt-stills", "adopt-videos", "plan", "review",
            "approve", "render", "new-take", "recover", "inspect-job", "qc", "report",
            "repair-plan", "lip-qc", "video-qc", "mouth-repair-plan", "mouth-repair-apply",
            "forecast-benchmark", "upscale-plan", "upscale-render", "upscale-recover",
            "upscale-qc", "upscale-finish", "finish", "animatic", "episode-qc",
            "layer-plan", "layer-apply", "video-visual-review",
        )
        out = io.StringIO()
        with redirect_stdout(out), self.assertRaises(SystemExit) as run:
            main(["--help"])
        self.assertEqual(run.exception.code, 0)
        help_text = out.getvalue()
        self.assertIn("常用委托", help_text)
        self.assertIn("按需低层", help_text)
        self.assertIn("COMMAND", help_text)
        self.assertLessEqual(len(help_text.splitlines()), 30)
        for command in expected:
            with self.subTest(command=command):
                self.assertIn(command, help_text)
                detail = io.StringIO()
                with redirect_stdout(detail), self.assertRaises(SystemExit) as run:
                    main(["not-a-real-project", command, "--help"])
                self.assertEqual(run.exception.code, 0)
                self.assertIn(command, detail.getvalue())
