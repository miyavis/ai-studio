"""Verify the one canonical portable Skill, including exact source copies."""
import hashlib
import json
from pathlib import Path
import re
import unittest
from urllib.parse import unquote


ROOT = Path(__file__).resolve().parents[2]
SKILL = ROOT / "docs/ai-studio-director"


def sha256(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


class SkillManifestTests(unittest.TestCase):
    def setUp(self):
        self.manifest = json.loads((SKILL / "manifest.json").read_bytes())

    def test_manifest_matches_all_source_and_packaged_files(self):
        expected = self.manifest["package_files_sha256"]
        actual = {path.relative_to(SKILL).as_posix() for path in SKILL.rglob("*")
                  if path.is_file()} - {"manifest.json"}
        self.assertEqual(set(expected), actual)
        for root, hashes in ((ROOT, self.manifest["source_sha256"]), (SKILL, expected)):
            for filename, digest in hashes.items():
                with self.subTest(filename=filename, root=root):
                    self.assertEqual(sha256(root / filename), digest)

    def test_portable_examples_are_exact_copies(self):
        projects = ("asset-flow-animation", "asset-flow-mv", "director-previs",
                    "production-benchmark", "production-control", "production-visual", "production-zimage")
        mapping = {f"examples/{name}/project.json": f"examples/{name}/project.json" for name in projects}
        mapping["examples/reference-workflow/production_kandinsky_imagesr_2x_api.json"] = (
            "workflows/image/production_kandinsky_imagesr_2x_api.json"
        )
        packaged = {path.relative_to(SKILL).as_posix() for path in (SKILL / "examples").rglob("*.json")}
        self.assertEqual(set(mapping), packaged)
        for target, source in mapping.items():
            with self.subTest(target=target):
                self.assertIn(source, self.manifest["source_sha256"])
                self.assertIn(target, self.manifest["package_files_sha256"])
                self.assertEqual((ROOT / source).read_bytes(), (SKILL / target).read_bytes())

    def test_portable_relative_links_are_resolved(self):
        count = 0
        for doc in SKILL.rglob("*.md"):
            for link in re.findall(r"\[[^\]]*\]\(([^)]+)\)", doc.read_text(encoding="utf-8")):
                if re.match(r"^[a-zA-Z][a-zA-Z0-9+.-]*:", link) or link.startswith("#"):
                    continue
                with self.subTest(doc=doc, link=link):
                    actual = (doc.parent / unquote(link.split("#", 1)[0])).resolve()
                    self.assertTrue(actual.is_relative_to(SKILL.resolve()))
                    self.assertTrue(actual.exists())
                count += 1
        self.assertEqual(count, self.manifest["relative_links_verified"])
