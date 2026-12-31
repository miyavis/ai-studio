"""Regression coverage at the workflow boundary; no renderer or generated media."""
import io
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

from ai_studio.core.comfy.runner.video_plan import plan_shot
from ai_studio.core.prompts import h3 as h3_prompt, lint as prompt_lint
from ai_studio.core.project import schema as project_validation
from ai_studio.core.review.quality import CandidateStore, _frame_context

WORKFLOWS = Path(__file__).resolve().parents[2] / "workflows"


class ShotCastTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = self.root = Path(tmp.name)
        self.frames, self.out = root / "keyframes", root / "output"
        self.frames.mkdir()
        self.out.mkdir()
        self.global_ref = root / "alice.png"
        self.global_ref.write_bytes(b"global identity")
        self.bob_ref = root / "bob.png"
        self.bob_ref.write_bytes(b"cast asset")
        self.project = {
            "quality": {"enabled": True}, "pika_use_identity_reference": True,
            "character_ref_image": str(self.global_ref), "character_anchor": "Alice in red",
            "onscreen_speaker": "Alice",
            "visual_assets": {"characters": {"bb": {"name": "Bob", "outfit": "blue jacket",
                "references": [{"path": "bob.png", "approved": True}]}}},
            "shots": [{"shot_id": sid, "keyframe_t2i_prompt": "A bench in a park",
                       "h3_motion_prompt": "Leaves drift.", **fields}
                      for sid, fields in [(1, {"cast": ["bb"]}), (2, {"cast": []}), (3, {})]],
        }
        self.store = CandidateStore(root)
        self.store.approve_reference(self.global_ref)
        for shot in self.project["shots"]:
            (self.frames / f'{shot["shot_id"]:03d}.png').write_bytes(b"old opening")

    def test_preview_and_video_evidence_agree_for_explicit_and_legacy_cast(self):
        for shot in self.project["shots"]:
            sid = shot["shot_id"]
            _sid, _ctx, _seed, _params, refs, prompt, anchor = _frame_context(
                self.project, shot, self.frames, "comic", "preview", self.store,
                "test", self.global_ref,
            )
            self.assertEqual(self.global_ref in refs, sid == 3)
            self.assertEqual(self.bob_ref in refs, sid == 1)
            self.assertEqual("Bob" in (prompt or ""), sid == 1)
            self.assertEqual("Alice" in anchor, sid == 3)
            self.assertEqual("unoccupied" in (prompt or ""), sid == 2)
            plan = plan_shot(
                shot, project=self.project, dur=4, video_mode="pika_ref2va",
                keyframes_dir=self.frames, out_dir=self.out, quality_store=None,
                character_anchor=self.project["character_anchor"], character_ref_path=self.global_ref,
                identity_image_sig="ref", wf_sig="test", refine_sig="", reference_audio_path=None,
                reference_audio_relation="reference", shot_audio_offset=0, quiet=True,
            )
            self.assertEqual("Alice" in plan.prompt, sid == 3)
            self.assertEqual(plan.identity_reference, sid == 3)
            self.assertEqual("Bob; blue jacket" in plan.prompt, sid == 1)
            self.assertEqual("<Subject 1>" in plan.prompt, sid != 2)
            self.assertEqual("unoccupied" in plan.prompt, sid == 2)

    def test_empty_cast_overrides_global_even_without_character_library(self):
        self.project.pop("visual_assets")
        empty = self.project["shots"][1]
        _sid, _ctx, _seed, _params, refs, prompt, anchor = _frame_context(
            self.project, empty, self.frames, "comic", "preview", self.store,
            "test", self.global_ref,
        )
        self.assertEqual((refs, anchor), ([], ""))
        self.assertNotIn("Alice", prompt)
        self.assertIn("unoccupied", prompt)
        self.assertEqual(h3_prompt.resolve_voice_mode(self.project,
            {**empty, "speaker": "Alice", "lip_sync": True, "narration": "line"}), ("i2v", "", False))

    def test_cast_speaker_matches_id_or_display_name_not_project_lead(self):
        shot = {"cast": ["bb"], "narration": "line"}
        for alias in ("bb", "Bob", "BOB"):
            self.assertEqual(h3_prompt.resolve_voice_mode(self.project, {**shot, "speaker": alias}),
                             ("r2v", alias, True))
        self.assertEqual(h3_prompt.resolve_voice_mode(self.project, {**shot, "speaker": "Alice"}),
                         ("i2v", "Bob", True))

    def test_ensemble_uses_visible_speaker_as_primary_without_losing_other_cast(self):
        shot = {"cast": ["visitor", "bb"], "speaker": "Bob"}
        casting = h3_prompt.resolve_shot_cast(self.project, shot)
        self.assertIn("Bob", casting.subject)
        self.assertIn("visitor", casting.frame_clause())
        self.assertIn("Bob", casting.frame_clause())

class ShotCastPreflightTests(unittest.TestCase):
    def project(self, **fields):
        shot = {
            "shot_id": 1, "duration": 4.0, "cast": ["bb"], "speaker": "Bob",
            "narration": "你好。", "lip_sync": True,
            "keyframe_t2i_prompt": "A seated person in a park.",
            "h3_motion_prompt": "The subject speaks gently.",
            **fields,
        }
        return {
            "character_anchor": "Alice in red", "onscreen_speaker": "Alice",
            "visual_assets": {"characters": {"bb": {"name": "Bob", "outfit": "blue jacket",
                                                  "references": []}}},
            "h3_backend": "pika_h3_ref2va", "compose": False, "shots": [shot],
        }

    def test_preflight_accepts_current_shot_speaker_alias_and_warns_no_offscreen(self):
        for label in ("Bob", "bb", "BOB"):
            p = self.project(speaker=label)
            with redirect_stdout(io.StringIO()) as log:
                self.assertIs(project_validation.validate_project(p, video_mode="pika_ref2va"), p)
            self.assertNotIn("（画外）", log.getvalue())

    def test_preflight_rejects_empty_cast_and_global_lead_speaker(self):
        for p, reason in [(self.project(cast=[]), r"cast=\[\]"),
                          (self.project(speaker="Alice"), "画外音不能驱动口型")]:
            with self.subTest(reason=reason), redirect_stdout(io.StringIO()):
                with self.assertRaisesRegex(ValueError, reason):
                    project_validation.validate_project(p, video_mode="pika_ref2va")
                finding = [f.rule for f in prompt_lint.lint_project(p, video_mode="pika_ref2va")
                           if f.level == "error"]
                self.assertIn("h3_lip_sync_cast_conflict", finding)

    def test_preflight_builds_the_same_subject_as_real_video_render(self):
        p = self.project()
        captured = []
        def capture(*args, **kwargs):
            value = h3_prompt.build_pika_ref2va_prompt(*args, **kwargs)
            captured.append(value)
            return value
        with patch.object(project_validation, "build_pika_ref2va_prompt", side_effect=capture),              patch.object(prompt_lint.shot_video, "build_pika_ref2va_prompt", side_effect=capture),              redirect_stdout(io.StringIO()):
            project_validation.validate_project(p, video_mode="pika_ref2va")
        self.assertEqual(len(captured), 2)
        for prompt in captured:
            self.assertIn("Bob; blue jacket", prompt)
            self.assertNotIn("Alice", prompt)
            self.assertIn("<Subject 1> (S1) speaks", prompt)
        p["shots"][0].update(cast=[], lip_sync=False, h3_motion_prompt="Leaves drift.")
        captured.clear()
        with patch.object(prompt_lint.shot_video, "build_pika_ref2va_prompt", side_effect=capture):
            prompt_lint.lint_project(p, video_mode="pika_ref2va")
        self.assertEqual(len(captured), 1)
        self.assertIn("unoccupied", captured[0])
        self.assertNotIn("<Subject 1>", captured[0])
        self.assertNotIn("Alice", captured[0])

    def test_lint_does_not_use_unused_global_identity_but_preserves_legacy(self):
        p = self.project()
        p["character_anchor"] = "a 21-year-old Alice"
        with redirect_stdout(io.StringIO()):
            self.assertIs(project_validation.validate_project(p, video_mode="pika_ref2va"), p)
        p["shots"][0].pop("cast")
        p["shots"][0]["speaker"] = "Alice"
        self.assertIn("t2i_numeric_age", [f.rule for f in prompt_lint.lint_project(p, video_mode="pika_ref2va")
                                          if f.level == "error"])
        p["character_anchor"] = "Alice in red"
        with redirect_stdout(io.StringIO()):
            self.assertIs(project_validation.validate_project(p, video_mode="pika_ref2va"), p)
            p["shots"][0]["speaker"] = "Bob"
            with self.assertRaisesRegex(ValueError, "画外音不能驱动口型"):
                project_validation.validate_project(p, video_mode="pika_ref2va")

if __name__ == "__main__":
    unittest.main()
