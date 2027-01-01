"""Repository-level contract for the public module-based command entry points."""
import importlib
import io
from contextlib import redirect_stdout
from pathlib import Path
import subprocess
import sys
import unittest


ROOT = Path(__file__).resolve().parents[2]
ENTRY_POINTS = ("production", "review_mv", "review_shots", "storyboard")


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
                result = subprocess.run(
                    [sys.executable, "-m", f"ai_studio.cli.{name}", "--help"],
                    cwd=ROOT, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=20,
                )
                self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
                self.assertNotIn("Traceback", result.stderr)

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
            "layer-plan", "layer-apply", "layer-promote", "video-visual-review",
            "editorial-register", "mix-register",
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
    def test_editorial_and_mix_cli_dispatch_preserve_exact_arguments(self):
        import json
        import types
        from unittest.mock import Mock, patch
        from ai_studio.cli.production import main

        visual = Mock(return_value={"status": "registered"})
        mix = Mock(return_value={"status": "registered"})
        selection = {"6": "a" * 32}
        spec = {"example": "value"}
        modules = {
            "ai_studio.core.production.editorial_candidates": types.SimpleNamespace(register=visual),
            "ai_studio.core.production.editorial_mix": types.SimpleNamespace(register=mix),
        }
        with patch.dict(sys.modules, modules), redirect_stdout(io.StringIO()):
            self.assertEqual(main(["project", "editorial-register", "6", "parent", "plan",
                                   "--spec", json.dumps(spec)]), 0)
            self.assertEqual(main(["project", "mix-register", "plan", "--selection", json.dumps(selection),
                                   "--spec", json.dumps(spec)]), 0)
            self.assertEqual(main(["project", "mix-register", "plan", "--selection", "{",
                                   "--spec", json.dumps(spec)]), 2)
        visual.assert_called_once_with("project", 6, "parent", "plan", spec)
        mix.assert_called_once_with("project", "plan", selection, spec)

    def test_compose_mix_id_is_explicit_and_legacy_compose_unchanged(self):
        import json
        from unittest.mock import patch
        from ai_studio.cli.production import main
        args = ["project", "compose", "plan", "--selection", json.dumps({"1": "attempt"}),
                "--destination", "output/new.mp4"]
        with patch("ai_studio.core.production.director_job.compose", return_value={"status":"composed"}) as compose:
            with redirect_stdout(io.StringIO()):
                self.assertEqual(main(args), 0)
                self.assertEqual(main(args + ["--mix-id", "newmix"]), 0)
            self.assertEqual(compose.call_args_list[0].kwargs, {"draft": False})
            self.assertEqual(compose.call_args_list[1].kwargs, {"draft": False, "mix_id":"newmix"})


class RetiredEntrypointsTests(unittest.TestCase):
    def test_old_execution_entrypoints_and_archived_code_are_absent(self):
        import importlib.util
        for name in ("run_mv", "run_comic"):
            self.assertIsNone(importlib.util.find_spec(f"ai_studio.cli.{name}"))
        for name in ("legacy_mv.py", "legacy_comic.py"):
            self.assertFalse((ROOT / "tests" / "fixtures" / name).exists())
