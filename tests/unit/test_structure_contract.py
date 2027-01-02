"""Structural invariants: public delivery entrypoints depend inward only."""
from pathlib import Path
import ast
import unittest


ROOT = Path(__file__).resolve().parents[2]


class StructureContractTests(unittest.TestCase):
    def test_src_layout_is_the_only_application_package(self):
        from ai_studio.paths import REPO_ROOT
        self.assertEqual(REPO_ROOT, ROOT)
        self.assertTrue((ROOT / "pyproject.toml").is_file())
        for name in ("cli", "core", "web"):
            self.assertFalse((ROOT / name).exists())
            self.assertTrue((ROOT / "src" / "ai_studio" / name / "__init__.py").is_file())

    def test_core_does_not_import_web_or_cli(self):
        violations = []
        for p in (ROOT / "src" / "ai_studio" / "core").rglob("*.py"):
            tree = ast.parse(p.read_text(encoding="utf-8-sig"), filename=str(p))
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    names = [alias.name for alias in node.names]
                elif isinstance(node, ast.ImportFrom) and node.level == 0:
                    names = [node.module or ""]
                else:
                    continue
                for mod in names:
                    if mod in {"ai_studio.web", "ai_studio.cli"} or mod.startswith(("ai_studio.web.", "ai_studio.cli.")):
                        violations.append((p.relative_to(ROOT).as_posix(), node.lineno, mod))
        self.assertEqual(violations, [])

    def test_optional_requirements_and_web_boundaries(self):
        requirements = ROOT / "requirements"
        self.assertTrue(all((requirements / name).is_file() for name in ("web.txt", "asr.txt", "test.txt")))
        self.assertIn("-r web.txt", (requirements / "test.txt").read_text(encoding="utf-8"))
        self.assertFalse(any(ROOT.glob("requirements-*.txt")))
        web = ROOT / "src" / "ai_studio" / "web"
        for name in ("reads", "reads/evidence", "reads/monitoring"):
            self.assertTrue((web / name / "__init__.py").is_file(), name)
        for retired in ("actions", "jobs"):
            self.assertFalse(any((web / retired).rglob("*.py")), retired)
        self.assertTrue((web / "app.py").is_file())

    def test_windows_launchers_are_grouped(self):
        self.assertEqual(list(ROOT.glob("*.bat")), [])
        scripts = ROOT / "scripts"
        names = {'启动制作控制台', '检测ComfyUI'}
        self.assertEqual({p.stem for p in scripts.glob("*.bat")}, names)
        for name in names:
            self.assertTrue((scripts / (name + ".ps1")).is_file())
            content = (scripts / (name + ".bat")).read_text(encoding="utf-8")
            self.assertIn(f'-File "%~dp0{name}.ps1" %*', content)
            self.assertIn("exit /b %ERRORLEVEL%", content)
