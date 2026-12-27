"""Read-only dialogue planning fixtures. No generated media or GPU."""
import copy
import hashlib
import importlib.util
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch


class DialogueDirectorTests(unittest.TestCase):
    def setUp(self):
        self.audio_bytes = b"opaque fixture bytes; metadata probe mocked"
        self.project = {"visual_assets": {"characters": {"a": {"name": "Alice"}}}}
        self.shot = {
            "shot_id": 1, "duration": 4, "cast": ["a", "b"], "speaker": "Alice", "lip_sync": True,
            "production": {"camera": {"view": "front", "shot_size": "medium_close"},
                           "dialogue": {"mode": "dialogue", "speaker": "a", "mouth_visible": True,
                                        "audio": {"path": "audio/approved.wav", "approved": True,
                                                  "sha256": hashlib.sha256(self.audio_bytes).hexdigest(),
                                                  "offset_seconds": 2, "duration_seconds": 4},
                                        "windows": [{"start_seconds": 0.25, "end_seconds": 1.5},
                                                    {"start_seconds": 2.0, "end_seconds": 3.75}]}}
        }

    def test_entrypoint_exists(self):
        self.assertIsNotNone(importlib.util.find_spec("ai_studio.core.director.dialogue"))

    def test_legacy_no_opt_in_has_no_plan(self):
        from ai_studio.core.director.dialogue import normalize_dialogue, plan_dialogue, require_legacy_dialogue_safe
        shot = {"shot_id": 1, "narration": "Dialogue", "lip_sync": True}
        self.assertIsNone(normalize_dialogue({}, shot))
        self.assertIsNone(plan_dialogue({}, shot))
        require_legacy_dialogue_safe([shot])

    def test_read_only_probe_proves_exact_file_and_preserves_pause(self):
        from ai_studio.core.director.dialogue import plan_dialogue
        before = copy.deepcopy(self.shot)
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "audio").mkdir()
            source = root / "audio/approved.wav"
            source.write_bytes(self.audio_bytes)
            with patch("ai_studio.core.director.dialogue._probe_audio_seconds", return_value=6.0) as probe:
                plan = plan_dialogue(self.project, self.shot, root)
            probe.assert_called_once_with(source.resolve())
            self.assertEqual(plan["status"], "ready", plan)
            self.assertEqual(plan["audio"]["source_duration_seconds"], 6.0)
            self.assertEqual(plan["listeners"], ["b"])
            self.assertEqual(plan["windows"][1]["start_seconds"], 2.0)
            self.assertEqual(plan["binding_status"], "advisory_only")
            self.assertIn("pauses", plan["prompt_direction"])
            self.assertIn("b", plan["prompt_direction"])
            self.assertNotIn("invent dialogue", plan["prompt_direction"].lower())
            self.assertEqual(source.read_bytes(), self.audio_bytes)
        self.assertEqual(before, self.shot)

    def test_probe_fails_closed_on_unapproved_file_hash_mismatch_and_overrun(self):
        from ai_studio.core.director.dialogue import plan_dialogue
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "audio").mkdir()
            source = root / "audio/approved.wav"
            source.write_bytes(self.audio_bytes)
            for update, reason in (({"approved": False}, "invalid_dialogue"),
                                   ({"sha256": "a" * 64}, "audio_unverified")):
                with self.subTest(reason=reason):
                    shot = copy.deepcopy(self.shot)
                    shot["production"]["dialogue"]["audio"].update(update)
                    with patch("ai_studio.core.director.dialogue._probe_audio_seconds") as probe:
                        plan = plan_dialogue(self.project, shot, root)
                    probe.assert_not_called()
                    self.assertEqual(plan["status"], "blocked")
                    self.assertIn(reason, {item["code"] for item in plan["findings"]})
            with patch("ai_studio.core.director.dialogue._probe_audio_seconds", return_value=5.9):
                plan = plan_dialogue(self.project, self.shot, root)
            self.assertEqual(plan["status"], "blocked")
            self.assertIn("outside", plan["findings"][-1]["message"])

    def test_duration_reuse_still_checks_bytes_and_each_interval(self):
        from ai_studio.core.director.dialogue import plan_dialogue
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "audio").mkdir()
            source = root / "audio/approved.wav"
            source.write_bytes(self.audio_bytes)
            with patch("ai_studio.core.director.dialogue._probe_audio_seconds", return_value=6.0) as probe:
                self.assertEqual(plan_dialogue(self.project, self.shot, root)["status"], "ready")
                over = copy.deepcopy(self.shot)
                over["production"]["dialogue"]["audio"]["offset_seconds"] = 3
                self.assertEqual(plan_dialogue(self.project, over, root)["status"], "blocked")
                source.write_bytes(self.audio_bytes[::-1])
                self.assertEqual(plan_dialogue(self.project, self.shot, root)["status"], "blocked")
                probe.assert_called_once()

    def test_probe_detects_replaced_file_during_probe(self):
        from ai_studio.core.director.dialogue import plan_dialogue
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "audio").mkdir()
            source = root / "audio/approved.wav"
            source.write_bytes(self.audio_bytes)

            def replace(path):
                path.write_bytes(b"changed")
                return 6.0

            with patch("ai_studio.core.director.dialogue._probe_audio_seconds", side_effect=replace):
                plan = plan_dialogue(self.project, self.shot, root)
            self.assertEqual(plan["status"], "blocked")
            self.assertIn("changed", plan["findings"][-1]["message"])

    def test_visible_speaker_exact_identity_and_window_validation(self):
        from ai_studio.core.director.dialogue import normalize_dialogue
        for changes in ({"speaker": "outside"}, {"speaker": ["a", "b"]}, {"mouth_visible": False},
                        {"windows": [{"start_seconds": 1, "end_seconds": 2},
                                     {"start_seconds": 1.5, "end_seconds": 3}]},
                        {"windows": [{"start_seconds": 0, "end_seconds": 4.1}]},
                        {"windows": [{"start_seconds": True, "end_seconds": 1}]}):
            with self.subTest(changes=changes):
                shot = copy.deepcopy(self.shot)
                shot["production"]["dialogue"].update(changes)
                with self.assertRaises(ValueError):
                    normalize_dialogue(self.project, shot)
        with self.assertRaisesRegex(ValueError, "speaker"):
            normalize_dialogue(self.project, dict(self.shot, speaker="b"))

    def test_source_escape_syntax_and_unverified_source(self):
        from ai_studio.core.director.dialogue import normalize_dialogue, plan_dialogue
        for raw in ("../approved.wav", "C:/approved.wav", "/audio/approved.wav", "audio/file.wav:evil",
                    "audio//approved.wav", "https://example/approved.wav", "audio/approved.m3u8"):
            with self.subTest(raw=raw):
                shot = copy.deepcopy(self.shot)
                shot["production"]["dialogue"]["audio"]["path"] = raw
                with self.assertRaisesRegex(ValueError, "audio.path"):
                    normalize_dialogue(self.project, shot)
        plan = plan_dialogue(self.project, self.shot)
        self.assertEqual(plan["status"], "needs_review")
        self.assertIsNone(plan["audio"]["source_duration_seconds"])

    def test_voiceover_singing_and_no_dialogue_are_distinct(self):
        from ai_studio.core.director.dialogue import plan_dialogue
        voiceover = copy.deepcopy(self.shot)
        voiceover.update(speaker="narrator", lip_sync=False)
        voiceover["production"]["dialogue"].update(mode="voiceover", speaker="narrator", mouth_visible=False)
        offscreen = plan_dialogue(self.project, voiceover)
        self.assertIn("off-screen", offscreen["prompt_direction"])
        self.assertEqual(offscreen["listeners"], ["a", "b"])
        self.assertFalse(offscreen["mouth_visible"])
        singing = copy.deepcopy(self.shot)
        singing["production"]["dialogue"]["mode"] = "singing"
        self.assertIn("singing", plan_dialogue(self.project, singing)["prompt_direction"])
        muted = dict(self.shot, production={"dialogue": {"mode": "none"}}, speaker="", lip_sync=False)
        plan = plan_dialogue(self.project, muted)
        self.assertEqual(plan["status"], "ready")
        self.assertIsNone(plan["audio"])
        self.assertEqual(plan["listeners"], [])
        self.assertNotIn("closed", plan["prompt_direction"])

    def test_camera_warns_without_claiming_to_observe_mouth(self):
        from ai_studio.core.director.dialogue import plan_dialogue
        shot = copy.deepcopy(self.shot)
        shot["production"]["camera"] = {"view": "back", "shot_size": "wide"}
        plan = plan_dialogue(self.project, shot)
        findings = {row["code"] for row in plan["findings"]}
        self.assertIn("mouth_visibility_review", findings)
        self.assertEqual(plan["mouth_visible"], True)

    def test_legacy_batch_and_direct_runner_reject_before_graph_or_audio_selection(self):
        from ai_studio.core.comfy.runner.video import render_h3_videos
        from ai_studio.core.comfy.runner.video_plan import plan_shot
        with patch("ai_studio.core.comfy.runner.video.comfy.load_json_tolerant") as load:
            with self.assertRaisesRegex(ValueError, "advisory"):
                render_h3_videos(None, [self.shot], None, None, video_mode="pika_ref2va")
            load.assert_not_called()
        with patch("ai_studio.core.comfy.runner.video_plan.voice_cache.matching_voice") as voice:
            with self.assertRaisesRegex(ValueError, "advisory"):
                plan_shot(self.shot, project=self.project, dur=4, video_mode="pika_ref2va",
                          keyframes_dir=None, out_dir=None, quality_store=None, character_anchor="",
                          character_ref_path=None, identity_image_sig="", wf_sig="", refine_sig="",
                          reference_audio_path=None, reference_audio_relation="reference", shot_audio_offset=0.)
            voice.assert_not_called()


    def test_standalone_plan_reads_only_the_requested_project_file_and_shot(self):
        import json
        from ai_studio.core.director.dialogue import plan_project_dialogue
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "audio").mkdir()
            (root / "audio/approved.wav").write_bytes(self.audio_bytes)
            project = {**self.project, "shots": [self.shot, {"shot_id": 2}]}
            project_path = root / "project.json"
            project_path.write_text(json.dumps(project), encoding="utf-8")
            with patch("ai_studio.core.director.dialogue._probe_audio_seconds", return_value=6.0) as probe:
                plan = plan_project_dialogue(root, 1)
            self.assertEqual(plan["status"], "ready", plan)
            self.assertEqual(plan["shot_id"], 1)
            self.assertEqual(plan["coverage"]["active"]["subject"], "a")
            self.assertEqual(plan["coverage"]["reverse_reactions"], [{"subject": "b", "lip_sync": False}])
            probe.assert_called_once()
            self.assertEqual(plan_project_dialogue(root, 2)["findings"][0]["code"], "dialogue_not_configured")
            self.assertEqual(plan_project_dialogue(root, True)["status"], "blocked")
            self.assertEqual(plan_project_dialogue(root, 3)["status"], "blocked")
            project["shots"].append(self.shot)
            project_path.write_text(json.dumps(project), encoding="utf-8")
            self.assertEqual(plan_project_dialogue(root, 1)["status"], "blocked")
