"""CLI regressions for storyboard approval. Offline fixtures, no renderer or audio."""
import contextlib
import io
import json
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import unittest

from ai_studio.core.review.quality import CandidateStore, QualityPending, ensure_storyboard_review
from ai_studio.cli.review_shots import main as review_cli
from ai_studio.cli.storyboard import main as preview_cli


BASE = Path(__file__).resolve().parents[2]


class AuditApprovalTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.project = {"title": "test", "quality": {"enabled": True, "storyboard_review": True},
                        "shots": [{"shot_id": sid, "duration": 4} for sid in (1, 2)]}
        self.store = CandidateStore(self.root)
        self.source = self.root / "image.png"
        self.source.write_bytes(b"dummy still")
        (self.root / "keyframes").mkdir()
        for sid in (1, 2):
            _, jobs = self.store.plan("image", sid, "ctx", 42)
            row = self.store.save("image", sid, jobs[0], self.source)
            self.store.select("image", sid, row["id"])
            self.store.promote(row, self.root / f"keyframes/{sid:03d}.png")
        self.write_project()
        self.timing = self.root / "output" / "镜头时长.json"
        self.timing.write_text("[4,4]", encoding="utf-8")

    def write_project(self):
        (self.root / "project.json").write_text(json.dumps(self.project), encoding="utf-8")

    def pending(self, durations):
        with self.assertRaises(QualityPending) as cm:
            ensure_storyboard_review(self.project, self.root, durations)
        match = re.search(r"approve-storyboard ([0-9a-f]{64})", str(cm.exception))
        self.assertIsNotNone(match, "the gate must print the exact review identifier")
        rid = match.group(1)
        folder = self.root / "output/review/storyboards" / rid
        self.assertIn(rid, (folder / "index.html").read_text(encoding="utf-8"))
        return rid, folder

    def test_normal_timing_export_cannot_overwrite_formal_and_cli_binds_exact_version(self):
        first, folder = self.pending([4, 4])
        first_page = (folder / "index.html").read_bytes()
        timing = self.root / "override.json"
        timing.write_text("[1, 7]", encoding="utf-8")
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(preview_cli([str(self.root), "--timing", str(timing)]), 0)
        preview = json.loads((self.root / "output/storyboard/timeline.json").read_text(encoding="utf-8"))
        self.assertEqual([s["duration"] for s in preview["shots"]], [1, 7])
        self.assertEqual((folder / "index.html").read_bytes(), first_page)
        self.assertEqual([s["duration"] for s in json.loads((folder / "timeline.json").read_text(
            encoding="utf-8"))["shots"]], [4, 4])
        self.assertEqual(review_cli([str(self.root), "approve-storyboard", first]), 0)
        ensure_storyboard_review(self.project, self.root, [4, 4])
        self.timing.write_text("[1,7]", encoding="utf-8")
        second, newer_folder = self.pending([1, 7])
        self.assertNotEqual(first, second)
        self.assertEqual((folder / "index.html").read_bytes(), first_page)
        self.assertNotEqual(newer_folder, folder)
        for args in ([], [first], ["../invalid"]):
            cp = subprocess.run([sys.executable, "-m", "ai_studio.cli.review_shots", str(self.root),
                                 "approve-storyboard", *args], cwd=BASE, capture_output=True, text=True, timeout=10)
            self.assertNotEqual(cp.returncode, 0)
            self.assertNotIn("Traceback", cp.stderr + cp.stdout)
            self.assertIn("版本", cp.stderr + cp.stdout)
        self.assertEqual(self.pending([1, 7])[0], second)
        self.assertEqual(review_cli([str(self.root), "approve-storyboard", second]), 0)
        ensure_storyboard_review(self.project, self.root, [1, 7])

    def test_tampered_html_timeline_manifest_and_asset_refuse_approval(self):
        rid, folder = self.pending([4, 4])
        paths = [folder / name for name in ("index.html", "timeline.json", "manifest.json")]
        paths.append(next((folder / "assets").iterdir()))
        for path in paths:
            with self.subTest(path=path.name):
                original = path.read_bytes()
                path.write_bytes(b"changed")
                with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                    self.assertNotEqual(review_cli([str(self.root), "approve-storyboard", rid]), 0)
                self.assertFalse((self.store.directory / "storyboard.json").exists())
                self.assertEqual(path.read_bytes(), b"changed")  # never silently re-bless corruption
                path.write_bytes(original)
        self.assertEqual(review_cli([str(self.root), "approve-storyboard", rid]), 0)
        paths[-1].write_bytes(b"changed after approval")
        with self.assertRaises((ValueError, QualityPending)):
            ensure_storyboard_review(self.project, self.root, [4, 4])

    def test_custom_output_cannot_target_formal_snapshot(self):
        _, folder = self.pending([4, 4])
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertNotEqual(preview_cli([str(self.root), "--output-dir",
                                             str(folder.relative_to(self.root))]), 0)

    def test_visual_brief_distinguishes_absent_and_explicit_empty_cast(self):
        from ai_studio.core.review.storyboard import visual_review_key
        self.project["character_anchor"] = "Alice"
        shot = self.project["shots"][0]
        implicit = visual_review_key(self.project, shot, "image")
        shot["cast"] = []
        explicit = visual_review_key(self.project, shot, "image")
        self.assertNotEqual(explicit, implicit)
        self.project["character_anchor"] = "different project lead"
        self.assertEqual(visual_review_key(self.project, shot, "image"), explicit)
        del shot["cast"]
        self.assertNotEqual(visual_review_key(self.project, shot, "image"), implicit)

    def test_changed_reference_and_selected_frame_invalidate_old_review(self):
        self.project["visual_assets"] = {"scenes": {"x": {
            "references": [{"path": "ref.png", "approved": True}]}}}
        self.project["shots"][0]["scene_id"] = "x"
        ref = self.root / "ref.png"
        ref.write_bytes(b"original reference")
        self.write_project()
        first, _ = self.pending([4, 4])
        ref.write_bytes(b"updated reference")
        self.assertNotEqual(review_cli([str(self.root), "approve-storyboard", first]), 0)
        second, _ = self.pending([4, 4])
        self.assertNotEqual(first, second)
        self.source.write_bytes(b"different selected frame")
        selected, jobs = self.store.plan("image", 1, "updated", 99)
        row = self.store.save("image", 1, jobs[0], self.source)
        self.store.select("image", 1, row["id"])
        self.store.promote(row, self.root / "keyframes/001.png")
        third, _ = self.pending([4, 4])
        self.assertNotIn(third, (first, second))
        self.assertNotEqual(review_cli([str(self.root), "approve-storyboard", second]), 0)
