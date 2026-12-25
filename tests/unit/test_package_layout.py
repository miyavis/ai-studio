"""Contract for the canonical package and repository resource layout."""
import importlib
from pathlib import Path
import unittest

from ai_studio.cli import run_comic, run_mv
from tests.fixtures import legacy_comic, legacy_mv
from ai_studio.core.comfy import client
from ai_studio.core.project import schema

ROOT = Path(__file__).resolve().parents[2]
GROUPS = {
    "comfy": ("client", "template", "h3_backend", "h3_grid", "runner"),
    "project": ("schema", "pipeline"),
    "production": ("assets", "pipeline", "qc", "finish", "routing"),
    "prompts": ("h3", "lint"),
    "review": ("quality", "storyboard", "mv"),
    "media": ("utils", "tags"),
    "cache": ("render", "voice"),
}
WORKFLOWS = {
    "image": ("t2i_comic_api", "t2i_mv_api", "production_qwen_ref_api"),
    "video": ("h3_api", "h3_api_mv", "h3_pika_ref2va_api", "h3_pika_ref2va_mv_api"),
    "audio": ("acestep_api", "tts_qwen3_api", "tts_qwen3_custom_api"),
}


class PackageLayoutTests(unittest.TestCase):
    def test_core_modules_live_in_responsibility_packages(self):
        self.assertEqual(sorted(p.name for p in (ROOT / "src" / "ai_studio" / "core").glob("*.py")), ["__init__.py"])
        for group, modules in GROUPS.items():
            for module in modules:
                with self.subTest(group=group, module=module):
                    loaded = importlib.import_module(f"ai_studio.core.{group}.{module}")
                    path = Path(loaded.__file__).resolve()
                    expected = ROOT / "src" / "ai_studio" / "core" / group / module
                    self.assertIn(path, (expected.with_suffix(".py"), expected / "__init__.py"))

    def test_resource_paths_and_cli_workflow_paths_match_current_layout(self):
        self.assertEqual(client.BASE_DIR, ROOT)
        self.assertEqual(schema.BASE_DIR, ROOT)
        self.assertFalse(list((ROOT / "workflows").glob("*.json")))
        for category, names in WORKFLOWS.items():
            for name in names:
                self.assertTrue((ROOT / "workflows" / category / f"{name}.json").is_file())
        expected = {
            "ACESTEP_WF_PATH": "audio", "TTS_QWEN3_WF_PATH": "audio",
            "TTS_QWEN3_CUSTOM_WF_PATH": "audio", "T2I_WF_PATH": "image",
            "H3_WF_PATH": "video", "H3_PIKA_WF_PATH": "video",
        }
        for launcher in (run_comic, run_mv):
            self.assertTrue(callable(launcher.main))
            self.assertFalse(hasattr(launcher, '_legacy_main'))
        for cli in (legacy_comic, legacy_mv):
            for attr, category in expected.items():
                if hasattr(cli, attr):
                    path = getattr(cli, attr)
                    self.assertEqual(path.parent, ROOT / "workflows" / category)
                    self.assertTrue(path.is_file())

    def test_test_packages_are_discoverable(self):
        self.assertFalse(list((ROOT / "tests").glob("test_*.py")))
        for package in ("unit", "integration"):
            folder = ROOT / "tests" / package
            self.assertTrue((folder / "__init__.py").is_file())
            self.assertTrue(list(folder.glob("test_*.py")))
