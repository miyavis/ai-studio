"""Offline coverage for candidate workflow: no model, audio or external service."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from ai_studio.core.comfy import client as comfy
from ai_studio.core.comfy.runner import video_graph
from ai_studio.core.comfy import runner as wr
from ai_studio.core.review.quality import (CandidateStore, QualityPending, digest, save_history, write_gallery,
                          configure_preview, context_id, ensure_storyboard_review,
                          approve_storyboard, validate_quality_project)
from ai_studio.core.project.pipeline import run_pipeline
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
        self.calls = []
        self.pending_workflows = {}

    def fake_queue(self, tasks):
        tasks = list(tasks)
        self.calls.extend(tasks)
        self.pending_workflows.update(tasks)
        return {key: {"prompt_id": str(key)} for key, wf in tasks}

    def fake_wait(self, submissions, **kwargs):
        results = {}
        for key in submissions:
            wf = self.pending_workflows[key]
            video = any(n.get("class_type") == "MiniMaxH3Director" for n in wf.values())
            ext, group = (".mp4", "videos") if video else (".png", "images")
            name = str(key) + ext
            (self.comfy / name).write_bytes(("mock:" + str(key)).encode())
            results[key] = {"status": "success", "history": {"outputs": {
                "save": {group: [{"filename": name, "subfolder": ""}]}}}}
        return results

    def mock_runtime(self):
        from contextlib import ExitStack
        stack = ExitStack()
        stack.enter_context(patch.object(comfy, "queue_prompts", side_effect=self.fake_queue))
        stack.enter_context(patch.object(comfy, "wait_for_all", side_effect=self.fake_wait))
        stack.enter_context(patch.object(comfy, "upload_image", side_effect=lambda x: Path(x).name))
        stack.enter_context(patch.object(comfy, "free_vram"))
        stack.enter_context(patch.object(comfy, "COMFY_OUTPUT_DIR", self.comfy))
        stack.enter_context(patch.object(video_graph, "pika_task_type", return_value="mock-r2v"))
        return stack

    def select_current(self, stage, sid):
        row = self.store.candidates(stage, sid)[-1]
        self.store.select(stage, sid, row["id"])
        return row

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

    def test_frames_preview_then_full_requires_selection(self):
        wf = BASE / "workflows/image/t2i_mv_api.json"
        with self.mock_runtime():
            with self.assertRaisesRegex(QualityPending, "preview"):
                wr.render_keyframes(wf, self.project, self.project["shots"], self.frames)
            self.assertEqual(len(self.calls), 2)
            for _, workflow in self.calls:
                sampler = next(n for n in workflow.values() if n["class_type"] == "KSampler")
                self.assertEqual(sampler["inputs"]["steps"], 20)
                self.assertFalse((self.frames/"001.png").exists())
            with self.assertRaises(QualityPending):
                wr.render_keyframes(wf, self.project, self.project["shots"], self.frames)
            self.assertEqual(len(self.calls), 2)
            for sid in (1, 2):
                self.select_current("preview", sid)
            with self.assertRaisesRegex(QualityPending, "image"):
                wr.render_keyframes(wf, self.project, self.project["shots"], self.frames)
            self.assertEqual(len(self.calls), 4)
            for _, workflow in self.calls[2:]:
                sampler = next(n for n in workflow.values() if n["class_type"] == "KSampler")
                self.assertEqual(sampler["inputs"]["steps"], 40)
                self.assertTrue(any(n["class_type"] == "LoadImage" for n in workflow.values()))
            for sid in (1, 2):
                self.select_current("image", sid)
            self.assertEqual(wr.render_keyframes(wf, self.project, self.project["shots"], self.frames),
                             {1: "success", 2: "success"})
            self.assertEqual(len(self.calls), 4)
            self.assertTrue((self.frames / "001.png").exists())
            self.assertEqual((self.out / "review/images/001.ok").read_text(), digest(self.frames/"001.png"))
            self.store.retry("image", 2, "artifact", 2)
            with self.assertRaisesRegex(QualityPending, "image"):
                wr.render_keyframes(wf, self.project, self.project["shots"], self.frames)
            self.assertEqual(len(self.calls), 6)
            self.assertTrue(all(key.startswith("image-2-") for key, wf in self.calls[4:]))
            self.assertTrue((self.frames/"002.png").exists()) # old selection untouched until next selection

    def test_anchor_must_be_selected_before_preview(self):
        wf = BASE / "workflows/image/t2i_mv_api.json"
        self.project["character_anchor"] = "Main hero, red coat"
        with self.mock_runtime():
            with self.assertRaisesRegex(QualityPending, "anchor"):
                wr.render_keyframes(wf, self.project, self.project["shots"], self.frames)
            self.assertEqual(len(self.calls), 1)
            self.assertFalse((self.root / "character_ref.png").exists())
            self.select_current("anchor", 0)
            with self.assertRaisesRegex(QualityPending, "preview"):
                wr.render_keyframes(wf, self.project, self.project["shots"], self.frames)
            self.assertTrue(self.store.reference_approved(self.root / "character_ref.png"))
            self.assertEqual(len(self.calls), 3)

    def test_missing_approved_frame_stops_video(self):
        wf = BASE / "workflows/video/h3_pika_ref2va_mv_api.json"
        (self.frames/"001.png").write_bytes(b"unapproved")
        with self.mock_runtime():
            status = wr.render_h3_videos(wf, self.project["shots"][:1], self.frames, self.out,
                                         project=self.project, video_mode="pika_ref2va")
        self.assertEqual(status, {1: "failed"})
        self.assertEqual(len(self.calls), 0)

    def test_visual_assets_are_injected_in_concept_preview(self):
        wf = BASE / "workflows/image/t2i_mv_api.json"
        self.project["visual_assets"] = {"characters": {"hero": {"references": [
           {"path": "source.png", "approved": True}], "description": "approved hero"}},
           "scenes": {"room": {"references": [{"path": "scene.png", "approved": True}]}}}
        (self.root/"scene.png").write_bytes(b"scene")
        self.project["shots"][0].update(cast=["hero"], scene_id="room")
        with self.mock_runtime(), self.assertRaises(QualityPending):
            wr.render_keyframes(wf, self.project, self.project["shots"][:1], self.frames)
        self.assertEqual(len(self.calls), 1)
        encoder = next(n for n in self.calls[0][1].values() if n["class_type"] == "TextEncodeQwenImage21")
        self.assertEqual(list(encoder["inputs"]["images"]), ["image_1", "image_2"])
        self.assertIn("approved hero", encoder["inputs"]["prompt"])

    def test_video_critical_first_same_stage_review(self):
        wf = BASE / "workflows/video/h3_pika_ref2va_mv_api.json"
        self.project["shots"][1]["quality_critical"] = True
        for sid in (1, 2):
            _, plans = self.store.plan("image", sid, "ctx", 42)
            row = self.store.save("image", sid, plans[0], self.source)
            self.store.select("image", sid, row["id"])
            self.store.promote(row, self.frames/f"{sid:03d}.png")
        with self.mock_runtime():
            with self.assertRaises(QualityPending):
                wr.render_h3_videos(wf, self.project["shots"], self.frames, self.out,
                                    project=self.project, video_mode="pika_ref2va")
            self.assertEqual(len(self.calls), 1)
            self.assertIsNone(self.store.current("video", 1))
            self.assertTrue(self.calls[0][0].startswith("video-2-"))
            self.select_current("video", 2)
            with self.assertRaises(QualityPending):
                wr.render_h3_videos(wf, self.project["shots"], self.frames, self.out,
                                    project=self.project, video_mode="pika_ref2va")
            self.assertEqual(len(self.calls), 2)
            self.assertTrue((self.out/"shot_002.mp4").exists())
            self.assertTrue(self.calls[1][0].startswith("video-1-"))
            self.select_current("video", 1)
            result = wr.render_h3_videos(wf, self.project["shots"], self.frames, self.out,
                                         project=self.project, video_mode="pika_ref2va")
            self.assertEqual(result, {1:"skipped", 2:"skipped"})
            self.assertEqual(len(self.calls), 2)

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
        wf = BASE / "workflows/image/t2i_comic_api.json"
        opening = self.frames / "001.png"
        opening.write_bytes(b"stale")
        shots = self.project["shots"][:1]
        with self.mock_runtime():
            with self.assertRaisesRegex(QualityPending, "首帧"):
                wr.render_tailframes(wf, self.project, shots, self.frames)
            _, plans = self.store.plan("image", 1, "current", 7)
            frame = self.store.save("image", 1, plans[0], self.source)
            self.store.select("image", 1, frame["id"])
            with self.assertRaisesRegex(QualityPending, "首帧"):
                wr.render_tailframes(wf, self.project, shots, self.frames)
            self.assertFalse(self.calls)
            self.store.promote(frame, opening)
            with self.assertRaisesRegex(QualityPending, "tail"):
                wr.render_tailframes(wf, self.project, shots, self.frames)
            self.assertEqual(len(self.calls), 1)

    def test_scene_reference_and_global_anchor_both_apply_and_track_changes(self):
        wf = BASE / "workflows/image/t2i_mv_api.json"
        self.project.update(character_anchor="hero in black", visual_assets={"scenes": {
            "street": {"references": [{"path": "source.png", "approved": True}]}}})
        shot = self.project["shots"][0]
        shot["scene_id"] = "street"
        with self.mock_runtime():
            with self.assertRaisesRegex(QualityPending, "anchor"):
                wr.render_keyframes(wf, self.project, [shot], self.frames)
            self.select_current("anchor", 0)
            with self.assertRaisesRegex(QualityPending, "preview"):
                wr.render_keyframes(wf, self.project, [shot], self.frames)
            row = self.select_current("preview", 1)
            self.assertEqual([Path(ref["path"]).name for ref in row["params"]["refs"]],
                             ["character_ref.png", "source.png"])
            self.assertEqual(row["params"]["render"]["steps"], 20)
            self.assertIn("hero in black", row["params"]["prompt"])
            self.project["character_anchor"] = "hero in white"
            with self.assertRaisesRegex(QualityPending, "anchor"):
                wr.render_keyframes(wf, self.project, [shot], self.frames)
            self.assertTrue(self.calls[-1][0].startswith("anchor-"))

    def test_critical_failure_never_prepares_ordinary_shot(self):
        wf = BASE / "workflows/video/h3_pika_ref2va_mv_api.json"
        self.project["shots"][1]["narration"] = "对话"
        with self.mock_runtime(), patch.object(comfy, "upload_image") as upload:
            result = wr.render_h3_videos(wf, self.project["shots"], self.frames, self.out,
                                        project=self.project, video_mode="pika_ref2va")
        self.assertEqual(result, {2: "failed"})
        upload.assert_not_called()
        self.assertFalse(self.calls)

    def test_direct_video_call_refuses_frame_approved_for_different_brief(self):
        shot = self.project["shots"][0]
        img_wf = BASE / "workflows/image/t2i_mv_api.json"
        with self.mock_runtime():
            for stage in ("preview", "image"):
                with self.assertRaises(QualityPending):
                    wr.render_keyframes(img_wf, self.project, [shot], self.frames)
                self.select_current(stage, 1)
            wr.render_keyframes(img_wf, self.project, [shot], self.frames)
            shot["keyframe_t2i_prompt"] = "completely different scenery"
            result = wr.render_h3_videos(BASE / "workflows/video/h3_pika_ref2va_mv_api.json", [shot],
                                        self.frames, self.out, project=self.project, video_mode="pika_ref2va")
        self.assertEqual(result, {1: "failed"})
        self.assertEqual(len(self.calls), 2)

    def test_validate_image_only_project_rejects_duplicate_shot_ids(self):
        self.project["shots"][1]["shot_id"] = 1
        with self.assertRaisesRegex(ValueError, "shot_id"):
            validate_quality_project(self.project, self.root)

    def test_pipeline_quality_pending_not_render_failure(self):
        state = {}
        def pending(project, state):
            raise QualityPending("waiting")
        with self.assertRaises(QualityPending):
            run_pipeline(self.project, [("preview", pending)], state=state)
        self.assertEqual(state["status"]["preview"], "waiting_review")
        self.assertEqual(state["errors"], [])

if __name__ == "__main__":
    unittest.main()
