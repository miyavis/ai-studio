"""Verify the one canonical portable Skill, including exact source copies."""
import hashlib
import json
from pathlib import Path
import re
import shutil
import tempfile
import unittest
from urllib.parse import unquote

from scripts.sync_versions import document, sync


ROOT = Path(__file__).resolve().parents[2]
SKILL = ROOT / "docs/ai-studio-director"


def sha256(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


class SkillManifestTests(unittest.TestCase):
    def setUp(self):
        self.manifest = json.loads((SKILL / "manifest.json").read_bytes())

    def test_release_versions_match(self):
        self.assertEqual(sync(ROOT), self.manifest["source_version"])

    def test_sync_preserves_unrelated_front_matter_and_body(self):
        path = SKILL / "roles/editor/SKILL.md"
        before = "---\nname: editor\nprotocol:\n  version: 3\n  parent: api\n"
        after = "\n  extra: yes\nschema:\n  version: 2\n  parent: root\n---\n# Editor\n"
        raw = before + "metadata:\n  version: old\n  parent: old" + after
        expected = before + 'metadata:\n  parent: "ai-studio-director"\n  version: "1.2.3"' + after
        self.assertEqual(document(raw, "1.2.3", path), expected)
        self.assertEqual(document(expected, "1.2.3", path), expected)

    def test_sync_discovers_new_role_and_renamed_reference(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            skill = root / SKILL.relative_to(ROOT)
            shutil.copytree(SKILL, skill)
            for name in [*self.manifest["source_sha256"], "CHANGELOG.md"]:
                target = root / name
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(ROOT / name, target)
            role = skill / "roles/editor/SKILL.md"
            role.parent.mkdir()
            role.write_bytes(b"---\nname: editor\n---\n# Editor\n")
            doc = skill / "references/extra.md"
            doc.write_bytes(b"# Extra\n")
            sync(root, write=True)
            renamed = doc.rename(skill / "references/renamed.md")
            with self.assertRaisesRegex(ValueError, "--write"):
                sync(root)
            sync(root, write=True)
            sync(root)
            data = json.loads((skill / "manifest.json").read_bytes())
            for base, key in ((root, "source_sha256"), (skill, "package_files_sha256")):
                self.assertNotIn(doc.relative_to(base).as_posix(), data[key])
                for path in (role, renamed):
                    self.assertEqual(data[key][path.relative_to(base).as_posix()], sha256(path))
            self.assertIn('parent: "ai-studio-director"', role.read_text(encoding="utf-8"))

    def test_release_sync_is_repeatable_and_preserves_history(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            skill = root / SKILL.relative_to(ROOT)
            shutil.copytree(SKILL, skill)
            for name in self.manifest["source_sha256"]:
                target = root / name
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(ROOT / name, target)
            (root / "pyproject.toml").write_bytes(b'[project]\nversion = "99.0.1"\n')
            log = root / "CHANGELOG.md"
            history = b"## [1.0.0]\n"
            log.write_bytes(history)
            with self.assertRaisesRegex(ValueError, "CHANGELOG"):
                sync(root, write=True)
            log.write_bytes(b"## [Unreleased]\n## [99.0.1]\n" + history)
            with self.assertRaisesRegex(ValueError, "--write"):
                sync(root)
            sync(root, write=True)
            self.assertEqual(sync(root, tag="v99.0.1"), "99.0.1")
            with self.assertRaisesRegex(ValueError, "Tag"):
                sync(root, tag="1.0.0")
            self.assertTrue(log.read_bytes().endswith(history))
            for doc in skill.rglob("SKILL.md"):
                header = doc.read_text(encoding="utf-8").split("\n---\n")[0]
                self.assertIn('  version: "99.0.1"', header)
                if doc.parent != skill:
                    self.assertIn('  parent: "ai-studio-director"', header)

    def test_visual_library_shared_by_all_modes(self):
        library = SKILL / "references/VISUAL_LIBRARY.md"
        text = library.read_text(encoding="utf-8")
        for name in ("国漫仙侠", "清透治愈", "梦幻超现实", "电影写实"):
            card = text.split("### " + name + "\n", 1)[1].split("\n#", 1)[0]
            for part in ("画风", "角色", "环境", "动态", "首帧示例", "动态示例"):
                self.assertIn("- " + part, card)
        for mode, requirement in (("MV", "批准音轨"), ("漫剧", "对白窗口"), ("小短片", "风向")):
            example = next(line for line in text.splitlines() if line.startswith("| " + mode + " |"))
            self.assertIn(requirement, example)
            self.assertTrue(any(style in example for style in ("国漫仙侠", "清透治愈", "梦幻超现实", "电影写实")))
        for role in ("art", "camera", "qa"):
            skill = SKILL / f"roles/ai-studio-{role}/SKILL.md"
            self.assertIn("VISUAL_LIBRARY.md", skill.read_text(encoding="utf-8"))
        presets = (SKILL / "references/SHORT_FILM_PRESETS.md").read_text(encoding="utf-8")
        for group in ("治愈自然", "超梦奇境", "温暖微剧情"):
            self.assertEqual(presets.count("| " + group + " · "), 4)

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
