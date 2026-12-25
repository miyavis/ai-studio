"""Regression coverage at the workflow boundary; no renderer or generated media."""
import json
import io
import sys
import tempfile
import unittest
from contextlib import ExitStack, redirect_stdout
from pathlib import Path
from unittest.mock import patch

from ai_studio.core.comfy import client as comfy
from ai_studio.core.comfy.runner import video_graph
from ai_studio.core.prompts import h3 as h3_prompt, lint as prompt_lint
from ai_studio.core.project import schema as project_validation
from ai_studio.core.comfy import runner as wr
from ai_studio.core.review.quality import CandidateStore, QualityPending
from tests.fixtures import legacy_comic as run_comic

WORKFLOWS = Path(__file__).resolve().parents[2] / "workflows"


class ShotCastTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = self.root = Path(tmp.name)
        self.frames, self.out = root / "keyframes", root / "output"
        self.frames.mkdir()
        self.out.mkdir()
        self.source = root / "fixture.png"
        self.source.write_bytes(b"mock image")
        self.movie = root / "fixture.mp4"
        self.movie.write_bytes(b"mock video")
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
        self.graphs = {}
        def submit(items):
            items = list(items)
            self.graphs.update(items)
            return {key: {"prompt_id": str(key)} for key, wf in items}
        def wait(items, **kwargs):
            result = {}
            for key in items:
                movie = any(n["class_type"] == "MiniMaxH3Director" for n in self.graphs[key].values())
                group, file = ("videos", self.movie) if movie else ("images", self.source)
                result[key] = {"status": "success", "history": {"outputs": {"node": {
                    group: [{"filename": file.name, "subfolder": ""}]}}}}
            return result
        stack = ExitStack()
        self.addCleanup(stack.close)
        for owner, name, opts in ((comfy, "queue_prompts", {"side_effect": submit}),
                           (comfy, "wait_for_all", {"side_effect": wait}),
                           (comfy, "upload_image", {"side_effect": lambda p: Path(p).name}),
                           (comfy, "free_vram", {}), (video_graph, "pika_task_type", {"return_value": "r2v"})):
            stack.enter_context(patch.object(owner, name, **opts))
        stack.enter_context(patch.object(comfy, "COMFY_OUTPUT_DIR", root))

    def test_final_qwen_and_pika_graphs_agree_for_explicit_empty_and_legacy_cast(self):
        shots = self.project["shots"]
        for stage in ("preview", "image"):
            with self.assertRaisesRegex(QualityPending, stage):
                wr.render_keyframes(WORKFLOWS / "image" / "t2i_comic_api.json", self.project, shots,
                                    self.frames, mode="comic")
            for sid in (1, 2, 3):
                row = self.store.candidates(stage, sid)[0]
                self.store.select(stage, sid, row["id"])
                graph = next(w for k, w in self.graphs.items() if k.startswith(f"{stage}-{sid}-"))
                inputs = next(n["inputs"] for n in graph.values() if n["class_type"] == "TextEncodeQwenImage21")
                refs = [graph[socket[0]]["inputs"]["image"] for socket in inputs.get("images", {}).values()]
                self.assertEqual("alice.png" in refs, sid == 3)
                self.assertEqual("bob.png" in refs, sid == 1)
                self.assertEqual("Bob" in inputs["prompt"], sid == 1)
                self.assertEqual("Alice" in inputs["prompt"], sid == 3)
                self.assertEqual("unoccupied" in inputs["prompt"], sid == 2)
        wr.render_keyframes(WORKFLOWS / "image" / "t2i_comic_api.json", self.project, shots, self.frames, mode="comic")
        with self.assertRaisesRegex(QualityPending, "video"):
            wr.render_h3_videos(WORKFLOWS / "video" / "h3_pika_ref2va_api.json", shots, self.frames,
                                self.out, project=self.project, video_mode="pika_ref2va")
        for sid in (1, 2, 3):
            graph = next(w for k, w in self.graphs.items() if k.startswith(f"video-{sid}-"))
            data = next(n["inputs"]["timeline_data"] for n in graph.values() if n["class_type"] == "MiniMaxH3Director")
            seg = json.loads(data)["segments"][0]
            self.assertEqual("Alice" in seg["prompt"], sid == 3)
            self.assertEqual("alice.png" in json.dumps(seg["refs"]), sid == 3)
            self.assertEqual("Bob; blue jacket" in seg["prompt"], sid == 1)
            self.assertEqual("<Subject 1>" in seg["prompt"], sid != 2)
            self.assertEqual("unoccupied" in seg["prompt"], sid == 2)

    def test_empty_cast_overrides_global_even_without_character_library(self):
        self.project.pop("visual_assets")
        empty = self.project["shots"][1]
        with self.assertRaisesRegex(QualityPending, "preview"):
            wr.render_keyframes(WORKFLOWS / "image" / "t2i_comic_api.json", self.project, [empty], self.frames)
        graph = next(iter(self.graphs.values()))
        prompt = next(n["inputs"]["prompt"] for n in graph.values() if n["class_type"] == "TextEncodeQwenImage21")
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

    def test_non_quality_workflow_cannot_reintroduce_global_identity(self):
        self.project["quality"]["enabled"] = False
        wr.render_keyframes(WORKFLOWS / "image" / "t2i_comic_api.json", self.project, self.project["shots"],
                            self.frames, mode="comic")
        prompt = lambda sid: next(n["inputs"]["prompt"] for n in self.graphs[sid].values()
                                  if n["class_type"] == "TextEncodeQwenImage21")
        self.assertIn("Bob", prompt(1))
        self.assertIn("unoccupied", prompt(2))
        self.assertNotIn("Alice", prompt(1) + prompt(2))
        self.assertIn("Alice", prompt(3))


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

    def test_comic_cli_passes_visible_cast_preflight_and_rejects_empty_lip_sync(self):
        with tempfile.TemporaryDirectory() as tmp, ExitStack() as stack:
            root = Path(tmp)
            project_file = root / "project.json"
            project_file.write_text(json.dumps(self.project()), encoding="utf-8")
            stack.enter_context(patch.object(sys, "argv", ["ai_studio.cli.run_comic", str(root)]))
            stack.enter_context(patch("builtins.input", return_value=""))
            mocks = {}
            for name, result in (
                ("step1_generate_bgm", True), ("step1b_generate_voices", [4.0]),
                ("render_keyframes", {1: "success"}), ("render_h3_videos", {1: "success"}),
                ("_write_comic_subtitles", None), ("step4_compose", None),
            ):
                mocks[name] = stack.enter_context(patch.object(run_comic, name, return_value=result))
            with redirect_stdout(io.StringIO()):
                run_comic._legacy_main()
            mocks["render_h3_videos"].assert_called_once()
            mocks["step4_compose"].assert_not_called()
            for mock in mocks.values():
                mock.reset_mock()
            project_file.write_text(json.dumps(self.project(cast=[])), encoding="utf-8")
            with redirect_stdout(io.StringIO()) as log, self.assertRaises(SystemExit) as exc:
                run_comic._legacy_main()
            self.assertEqual(exc.exception.code, 1)
            self.assertIn("cast=[]", log.getvalue())
            for mock in mocks.values():
                mock.assert_not_called()


if __name__ == "__main__":
    unittest.main()
