"""Offline coverage for candidate workflow: no model, audio or external service."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from ai_studio.core.review.quality import (CandidateStore, QualityPending, digest, save_history, write_gallery, _frame_context,
                          configure_preview, context_id, ensure_storyboard_review,
                          approve_storyboard, validate_quality_project)
from ai_studio.cli.review_shots import main as review_main

BASE = Path(__file__).resolve().parents[2]


class QualityTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.store = CandidateStore(self.root)
        self.source = self.root / "source.png"
        self.source.write_bytes(b"placeholder candidate")
        self.comfy = self.root / "mock-comfy"
        self.comfy.mkdir()
        self.project = {"quality": {"enabled": True}, "shots": [
            {"shot_id": 1, "duration": 4, "keyframe_t2i_prompt": "wide shot", "h3_motion_prompt": "pan"},
            {"shot_id": 2, "duration": 4, "keyframe_t2i_prompt": "detail", "h3_motion_prompt": "tilt"},
        ]}
        (self.root / "project.json").write_text(json.dumps(self.project))
        self.frames = self.root / "keyframes"
        self.frames.mkdir()
        self.out = self.root / "output"
        self.out.mkdir()

    def test_candidate_attempt_stable_and_history(self):
        _, plans = self.store.plan("preview", 1, "ctx", 42)
        first = self.store.save("preview", 1, plans[0], self.source)
        self.assertEqual(self.store.plan("preview", 1, "ctx", 42)[1], [])
        self.store.select("preview", 1, first["id"])
        self.assertEqual(self.store.selected("preview", 1)["id"], first["id"])
        self.store.plan("image", 1, "full", 33)
        self.store.retry("preview", 1, "composition", count=3)
        self.assertIsNone(self.store.selected("preview", 1))
        self.assertTrue(self.store.current("image", 1)["context"].startswith("invalidated-"))
        with self.assertRaises(ValueError):
            self.store.select("preview", 1, first["id"])
        _, jobs = self.store.plan("preview", 1, "ctx", 42)
        self.assertEqual(len({x["seed"] for x in jobs}), 3)
        self.assertNotIn(42, [x["seed"] for x in jobs])
        self.assertTrue(first["path"].exists())
        self.assertEqual(digest(first["path"]), first["sha256"])

    def test_content_changes_and_corruption_reject_selection(self):
        _, jobs = self.store.plan("image", 1, "A", 42)
        row = self.store.save("image", 1, jobs[0], self.source)
        self.store.select("image", 1, row["id"])
        self.store.plan("image", 1, "B", 42)
        self.assertIsNone(self.store.selected("image", 1))
        self.store.plan("image", 1, "A", 42)
        row["path"].write_bytes(b"tampered")
        self.assertIsNone(self.store.selected("image", 1))

    def test_preserves_multi_output_and_prior_canonical(self):
        _, jobs = self.store.plan("image", 1, "ctx", 42)
        for name in ("a.png", "b.png"):
            (self.comfy/name).write_bytes(name.encode())
        hist = {"outputs": {"save": {"images": [{"filename": "a.png"}, {"filename": "b.png"},
                                                  {"filename": "../source.png"}]}}}
        rows = save_history(self.store, "image", 1, jobs[0], hist, self.comfy)
        self.assertEqual(len(rows), 2)
        self.assertNotEqual(rows[0]["path"], rows[1]["path"])
        dst = self.frames / "001.png"
        dst.write_bytes(b"old user asset")
        chosen = self.store.select("image", 1, rows[1]["id"])
        self.store.promote(chosen, dst)
        self.assertEqual(dst.read_bytes(), b"b.png")
        self.assertEqual([p.read_bytes() for p in (self.store.directory / "archives/image/001").iterdir()],
                         [b"old user asset"])
        self.assertEqual(rows[0]["path"].read_bytes(), b"a.png")

    def test_gallery_cli_and_seed_validation(self):
        _, jobs = self.store.plan("preview", 1, "ctx", 42)
        row = self.store.save("preview", 1, jobs[0], self.source)
        path = write_gallery(self.root, self.project)
        self.assertIn(row["id"], path.read_text())
        self.assertEqual(review_main([str(self.root), "select", "preview", "1", row["id"]]), 0)
        self.assertEqual(review_main([str(self.root), "retry", "preview", "1", "--reason", "identity", "--seed", "123"]), 0)
        self.assertEqual(self.store.request("preview", 1)["seed"], 123)
        with self.assertRaises(ValueError):
            self.store.retry("preview", 1, "identity", count=2, seed=123)
        self.project["quality"]["preview_scale"] = -1
        with self.assertRaises(ValueError):
            validate_quality_project(self.project, self.root)

    def test_storyboard_gate_timing_and_selection(self):
        self.project["quality"]["storyboard_review"] = True
        for sid in (1, 2):
            _, jobs = self.store.plan("image", sid, "ctx", 42)
            row = self.store.save("image", sid, jobs[0], self.source)
            self.store.select("image", sid, row["id"])
            self.store.promote(row, self.frames/f"{sid:03d}.png")
        (self.out / "镜头时长.json").write_text("[4,4]")
        with self.assertRaises(QualityPending):
            ensure_storyboard_review(self.project, self.root, [4,4])
        pending = json.loads((self.store.directory / "storyboard-preview.json").read_text())
        approve_storyboard(self.project, self.root, pending["review_id"])
        ensure_storyboard_review(self.project, self.root, [4,4])
        with self.assertRaises(QualityPending):
            ensure_storyboard_review(self.project, self.root, [5,4])

    def test_promotion_follows_current_choice_and_invalidates_dependents(self):
        _, jobs = self.store.plan("image", 1, "ctx", 5)
        first = self.store.save("image", 1, jobs[0], self.source)
        self.source.write_bytes(b"alternative")
        second = self.store.save("image", 1, jobs[0], self.source)
        dst = self.frames / "001.png"
        with self.assertRaises(ValueError):
            self.store.promote(first, dst)
        self.assertFalse(dst.exists())
        self.store.select("image", 1, first["id"])
        _, jobs = self.store.plan("video", 1, "v", 8)
        clip = self.root / "fixture.mp4"
        clip.write_bytes(b"mock")
        video = self.store.save("video", 1, jobs[0], clip)
        self.store.select("video", 1, video["id"])
        self.store.select("image", 1, first["id"])
        self.assertIsNotNone(self.store.selected("video", 1))
        self.store.select("image", 1, second["id"])
        self.assertIsNone(self.store.selected("video", 1))
        with self.assertRaises(ValueError):
            self.store.promote(first, dst)
        self.store.promote(second, dst)
        self.assertEqual(dst.read_bytes(), b"alternative")

    def test_explicit_history_restore_matches_inputs_and_expires_on_retry(self):
        _, jobs = self.store.plan("preview", 1, "A", 5)
        old = self.store.save("preview", 1, jobs[0], self.source)
        self.store.retry("preview", 1, "artifact")
        self.assertEqual(review_main([str(self.root), "select", "preview", "1", old["id"], "--from-history"]), 0)
        selected, plans = self.store.plan("preview", 1, "A", 5)
        self.assertEqual((selected["id"], plans), (old["id"], []))
        self.store.retry("preview", 1, "identity")
        self.assertIsNone(self.store.selected("preview", 1))
        self.assertEqual(self.store.request("preview", 1)["attempt"], 2)
        self.store.plan("preview", 1, "different inputs", 5)
        with self.assertRaises(ValueError):
            self.store.select("preview", 1, old["id"], from_history=True)

    def test_only_hashes_selected_candidate_on_resume(self):
        _, jobs = self.store.plan("image", 1, "A", 1)
        row = self.store.save("image", 1, jobs[0], self.source)
        for _ in range(3):
            self.store.save("image", 1, jobs[0], self.source)
        self.store.select("image", 1, row["id"])
        with patch("ai_studio.core.review.quality.digest", wraps=digest) as hashes:
            selected, jobs = self.store.plan("image", 1, "A", 1)
        self.assertEqual((selected["id"], jobs), (row["id"], []))
        self.assertEqual(hashes.call_count, 1)

    def test_tail_requires_matching_approved_opening_frame(self):
        shot = self.project["shots"][0] | {"endframe_t2i_prompt": "Subject turns away."}
        opening = self.frames / "001.png"
        with self.assertRaises(QualityPending):
            _frame_context(self.project, shot, self.frames, "mv", "tail", self.store, "wf", None)
        _, jobs = self.store.plan("image", 1, "opening", 42)
        row = self.store.save("image", 1, jobs[0], self.source)
        chosen = self.store.select("image", 1, row["id"])
        self.store.promote(chosen, opening)
        self.assertEqual(
            _frame_context(self.project, shot, self.frames, "mv", "tail", self.store, "wf", None)[4],
            [opening],
        )
        opening.write_bytes(b"unapproved replacement")
        with self.assertRaises(QualityPending):
            _frame_context(self.project, shot, self.frames, "mv", "tail", self.store, "wf", None)

    def test_validate_image_only_project_rejects_duplicate_shot_ids(self):
        self.project["shots"][1]["shot_id"] = 1
        with self.assertRaisesRegex(ValueError, "shot_id"):
            validate_quality_project(self.project, self.root)

if __name__ == "__main__":
    unittest.main()
