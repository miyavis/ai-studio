"""Test profile selection is conservative; no legitimate full-suite case is hidden."""
from pathlib import Path
from contextlib import redirect_stdout, redirect_stderr
import importlib.util
import io
import subprocess
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts/test_suite.py"


class ProfileTests(unittest.TestCase):
    def runner(self):
        self.assertTrue(SCRIPT.is_file(), "test profile entrypoint is missing")
        spec = importlib.util.spec_from_file_location("test_suite_profiles", SCRIPT)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module

    def test_smoke_contains_critical_gates_and_self_tests(self):
        runner = self.runner()
        p = runner.plan(ROOT, "smoke")
        self.assertEqual(p["effective"], "smoke")
        self.assertIn("tests.unit.test_visual_gate_regressions", p["modules"])
        self.assertIn("tests.unit.test_drama", p["modules"])
        self.assertIn("tests.unit.test_test_suite", p["modules"])
        self.assertEqual(len(p["modules"]), len(set(p["modules"])))
        self.assertTrue(set(p["modules"]) <= set(runner.plan(ROOT, "unit")["modules"]))

    def test_real_git_combines_committed_staged_worktree_untracked_and_deduplicates(self):
        runner = self.runner()
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            def git(*args):
                return subprocess.check_output(["git", "-C", str(root), *args], stderr=subprocess.STDOUT, text=True).strip()
            def write(name, content):
                p = root / name
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_text(content, encoding="utf-8")
            git("init", "-q")
            git("config", "user.name", "Test")
            git("config", "user.email", "test@example.invalid")
            write("README.md", "initial")
            write("tests/unit/test_example.py", "# initial")
            write("tests/unit/test_changed.py", "# initial")
            write("scripts/identity-study.ps1", "# initial")
            git("add", "."); git("commit", "-qm", "initial")
            base = git("rev-parse", "HEAD")
            write("README.md", "committed")
            git("add", "README.md"); git("commit", "-qm", "docs")
            write("tests/unit/test_example.py", "# staged")
            git("add", "tests/unit/test_example.py")
            write("tests/unit/test_example.py", "# worktree")
            write("tests/unit/test_changed.py", "# worktree")
            write("tests/unit/test_untracked.py", "# untracked")
            write("scripts/identity-study.ps1", "# research")
            paths, resolved = runner.git_paths(root, base)
            self.assertEqual(resolved, base)
            self.assertEqual(set(paths), {"README.md", "tests/unit/test_example.py", "tests/unit/test_changed.py", "tests/unit/test_untracked.py", "scripts/identity-study.ps1"})
            self.assertEqual(len(paths), len(set(paths)))

    def test_changed_selects_supported_test_and_research_with_smoke(self):
        runner = self.runner()
        p = runner.select_changed(ROOT, ["tests/unit/test_prompt_lint.py", "src/ai_studio/cli/identity_study.py", "README.md", "tests/unit/test_prompt_lint.py"], "base")
        self.assertEqual(p["effective"], "changed")
        self.assertTrue(set(runner.SMOKE) < set(p["modules"]))
        self.assertIn("tests.unit.test_prompt_lint", p["modules"])
        self.assertIn("tests.integration.test_identity_study", p["modules"])
        self.assertEqual(len(p["modules"]), len(set(p["modules"])))
        self.assertTrue(p["reasons"])

    def test_readme_only_selection_includes_manifest(self):
        runner = self.runner()
        p = runner.select_changed(ROOT, ["README.md"], "base")
        self.assertEqual(p["effective"], "changed")
        self.assertIn("tests.unit.test_skill_manifest", p["modules"])

    def test_manifest_preflight_stops_before_discovery(self):
        runner = self.runner()
        with patch.object(runner, "manifest_preflight", return_value=2, create=True) as preflight, \
                patch.object(runner, "plan", side_effect=AssertionError("must not discover on failure")), \
                patch.object(runner.os, "chdir"), patch.object(runner.sys, "path", list(runner.sys.path)), \
                redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
            self.assertEqual(runner.main(["full"]), 2)
        preflight.assert_called_once_with(ROOT)

    def test_manifest_preflight_is_read_only_check_and_propagates_failure(self):
        runner = self.runner()
        with patch.object(runner.subprocess, "run", return_value=subprocess.CompletedProcess([], 2)) as run, \
                redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
            self.assertEqual(runner.manifest_preflight(ROOT), 2)
        command = run.call_args.args[0]
        self.assertEqual(command[-2:], [str(ROOT / "scripts/sync_versions.py"), "--check"])
        self.assertEqual(run.call_args.kwargs["cwd"], ROOT)

    def test_changed_frontend_styles_and_browser_free_fixture(self):
        runner = self.runner()
        p = runner.select_changed(ROOT, ["src/ai_studio/web/static/studio-audio.css",
                                         "tests/unit/test_web_frontend.mjs"], "base")
        self.assertEqual(p["effective"], "changed")
        self.assertIn("tests.unit.test_web_frontend", p["modules"])
        self.assertIn("tests.integration.test_web_workbench", p["modules"])

    def test_changed_falls_back_for_unknown_shared_security_deleted_or_reused_fixture(self):
        runner = self.runner()
        for path in ("src/ai_studio/core/production/visual_review.py", "tests/fixtures/legacy_comic.py",
                     "config.json", "missing.py", "tests/integration/test_director_011_delivery.py"):
            with self.subTest(path=path):
                p = runner.select_changed(ROOT, [path], "base")
                self.assertEqual(p["effective"], "full")
                self.assertEqual(p["modules"], runner.plan(ROOT, "full")["modules"])
                self.assertTrue(any(path in reason for reason in p["reasons"]))

    def test_relative_fixture_import_is_shared(self):
        runner = self.runner()
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            tests = root / "tests/unit"
            tests.mkdir(parents=True)
            (tests / "test_example.py").write_text("def fixture(): pass", encoding="utf8")
            (tests / "test_consumer.py").write_text("from .test_example import fixture", encoding="utf8")
            self.assertTrue(runner.reused_test(root, "tests/unit/test_example.py"))

    def test_unresolved_git_index_is_not_a_narrow_selection(self):
        runner = self.runner()
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            def git(*args):
                return subprocess.check_output(["git", "-C", str(root), *args], stderr=subprocess.STDOUT, text=True).strip()
            p = root / "README.md"
            git("init", "-q"); git("config", "user.name", "Test"); git("config", "user.email", "test@example.invalid")
            p.write_text("base", encoding="utf8"); git("add", "."); git("commit", "-qm", "base")
            branch = git("branch", "--show-current")
            git("checkout", "-qb", "other")
            p.write_text("other", encoding="utf8"); git("commit", "-qam", "other")
            git("checkout", "-q", branch)
            p.write_text("ours", encoding="utf8"); git("commit", "-qam", "ours")
            merge = subprocess.run(["git", "-C", str(root), "merge", "other"], capture_output=True)
            self.assertNotEqual(merge.returncode, 0)
            p.write_text("resolved in worktree but not staged", encoding="utf8")
            with self.assertRaises(ValueError):
                runner.git_paths(root, "HEAD")

    def test_no_changes_is_visible_smoke_and_git_failure_full(self):
        runner = self.runner()
        p = runner.select_changed(ROOT, [], "base")
        self.assertEqual(p["effective"], "changed")
        self.assertEqual(set(p["modules"]), set(runner.SMOKE))
        self.assertTrue(p["reasons"])
        with tempfile.TemporaryDirectory() as folder:
            p = runner.plan(Path(folder), "changed", "invalid")
            self.assertEqual(p["effective"], "full")
            self.assertTrue(p["reasons"])

    def test_actual_list_cli_and_invalid_argument(self):
        self.runner()
        result = subprocess.run([__import__("sys").executable, "-B", str(SCRIPT), "smoke", "--list"], cwd=ROOT, capture_output=True, text=True, encoding="utf8")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("tests.unit.test_visual_gate_regressions", result.stdout)
        self.assertIn("smoke", result.stdout)
        result = subprocess.run([__import__("sys").executable, "-B", str(SCRIPT), "unit", "--base", "HEAD"], cwd=ROOT, capture_output=True, text=True, encoding="utf8")
        self.assertEqual(result.returncode, 2)

    def test_exit_status_from_real_unittest_success_and_failure(self):
        runner = self.runner()
        class Pass(unittest.TestCase):
            def runTest(self): self.assertTrue(True)
        class Fail(unittest.TestCase):
            def runTest(self): self.fail("intentional")
        with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
            self.assertEqual(runner.run_suite(unittest.TestSuite([Pass()])), 0)
            self.assertEqual(runner.run_suite(unittest.TestSuite([Fail()])), 1)
            self.assertEqual(runner.run_suite(unittest.TestSuite()), 2)

    def test_timing_does_not_call_overridden_test_id(self):
        runner = self.runner()
        class Pass(unittest.TestCase):
            id = "not a method"
            def runTest(self): self.assertTrue(True)
        output = io.StringIO()
        with redirect_stdout(output), redirect_stderr(io.StringIO()):
            self.assertEqual(runner.run_suite(unittest.TestSuite([Pass()])), 0)
        self.assertIn("Module time:", output.getvalue())
        self.assertIn("1 tests", output.getvalue())
