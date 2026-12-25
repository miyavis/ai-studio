"""Offline tests for batched keyframe / video / TTS rendering."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from ai_studio.core.comfy import client as comfy
from ai_studio.core.comfy.runner import video_graph
from ai_studio.core.comfy.runner import common
from ai_studio.core.comfy import client as cc
from ai_studio.core.comfy.runner import render_h3_videos, render_keyframes
from tests.fixtures import legacy_comic as run_comic


WF_DIR = cc.BASE_DIR / "workflows"


def _history(kind, filename, subfolder, prompt_id="p1"):
    return {
        prompt_id: {
            "status": {"status_str": "success", "messages": []},
            "outputs": {"9": {kind: [{"filename": filename, "subfolder": subfolder}]}},
        }
    }


class OutputPrefixTests(unittest.TestCase):
    def test_sets_only_save_nodes(self):
        wf = {
            "1": {"class_type": "SaveImage", "inputs": {"filename_prefix": "old"}},
            "2": {"class_type": "SaveAudioAdvanced", "inputs": {"filename_prefix": "old"}},
            "3": {"class_type": "VHS_VideoCombine", "inputs": {"filename_prefix": "old"}},
            "4": {"class_type": "KSampler", "inputs": {"filename_prefix": "keep"}},
        }
        cc.set_output_prefix(wf, "keyframe/001_")
        self.assertEqual(wf["1"]["inputs"]["filename_prefix"], "keyframe/001_")
        self.assertEqual(wf["2"]["inputs"]["filename_prefix"], "keyframe/001_")
        self.assertEqual(wf["3"]["inputs"]["filename_prefix"], "keyframe/001_")
        self.assertEqual(wf["4"]["inputs"]["filename_prefix"], "keep")


class BatchedKeyframeTests(unittest.TestCase):
    def test_batched_keyframes_map_to_shot_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            keyframes, comfy_out = root / "keyframes", root / "comfy_out"
            keyframes.mkdir()
            (comfy_out / "keyframe").mkdir(parents=True)
            (comfy_out / "keyframe" / "001_00001.png").write_bytes(b"png")
            captured = {}

            def fake_queue(tasks):
                captured["tasks"] = list(tasks)
                return {1: {"prompt_id": "p1", "error": None}}

            history = _history("images", "001_00001.png", "keyframe")
            with patch.object(comfy, "COMFY_OUTPUT_DIR", comfy_out), \
                 patch.object(comfy, "queue_prompts", side_effect=fake_queue), \
                 patch.object(comfy, "wait_for_all", return_value={1: {
                     "status": "success", "prompt_id": "p1", "error": None,
                     "history": history["p1"],
                 }}), \
                 patch.object(comfy, "free_vram"):
                status = render_keyframes(
                    WF_DIR / "image" / "t2i_mv_api.json",
                    {"character_anchor": "", "style_suffix": "", "negative_prompt": ""},
                    [{"shot_id": 1, "keyframe_t2i_prompt": "a scene"}],
                    keyframes, mode="mv",
                )
            self.assertEqual(status, {1: "success"})
            self.assertTrue((keyframes / "001.png").exists())
            self.assertEqual(captured["tasks"][0][0], 1)
            save_node = next(n for n in captured["tasks"][0][1].values()
                             if n["class_type"] == "SaveImage")
            self.assertEqual(save_node["inputs"]["filename_prefix"], "keyframe/001_")

    def test_character_reference_is_connected_with_resolution_and_token(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            keyframes, ref_image = root / "keyframes", root / "ref.png"
            keyframes.mkdir()
            ref_image.write_bytes(b"png")
            captured = {}

            def fake_queue(tasks):
                captured["tasks"] = list(tasks)
                return {1: {"prompt_id": "p1", "error": None}}

            with patch.object(comfy, "upload_image", return_value="ref.png") as upload, \
                 patch.object(comfy, "queue_prompts", side_effect=fake_queue), \
                 patch.object(comfy, "wait_for_all", return_value={1: {
                     "status": "failed", "prompt_id": "p1", "error": "stub", "history": {},
                 }}), \
                 patch.object(comfy, "free_vram"):
                render_keyframes(
                    WF_DIR / "image" / "t2i_mv_api.json",
                    {
                        "character_anchor": "", "style_suffix": "", "negative_prompt": "",
                        "character_ref_image": str(ref_image),
                    },
                    [{"shot_id": 1, "keyframe_t2i_prompt": "a scene"}],
                    keyframes, mode="mv",
                )
            upload.assert_called_once()
            wf = captured["tasks"][0][1]
            encoded = next(n for n in wf.values() if n["class_type"] == "TextEncodeQwenImage21")
            images = encoded["inputs"]["images"]
            self.assertIn("image_1", images)
            self.assertEqual(wf[images["image_1"][0]]["class_type"], "LoadImage")
            self.assertEqual(encoded["inputs"]["resolution"], 1024)
            self.assertIn("Use <image1> as the visual reference", encoded["inputs"]["prompt"])


class BatchedVideoTests(unittest.TestCase):
    def test_pika_mv_offscreen_lyrics_receive_song_reference(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            frames, output = root / "frames", root / "output"
            frames.mkdir()
            output.mkdir()
            (frames / "001.png").write_bytes(b"image")
            song, excerpt = root / "song.wav", root / "excerpt.wav"
            song.write_bytes(b"song")
            excerpt.write_bytes(b"audio")
            captured = []
            def submit(tasks):
                captured.extend(tasks)
                return {1: {"prompt_id": "p1", "error": None}}
            with patch.object(video_graph, "pika_task_type", return_value="r2v"), \
                 patch.object(comfy, "upload_image", return_value="scene.png"), \
                 patch.object(video_graph, "_slice_pika_audio_reference", return_value=excerpt) as slice_audio, \
                 patch.object(comfy, "upload_audio", return_value="audio.wav"), \
                 patch.object(comfy, "queue_prompts", side_effect=submit), \
                 patch.object(comfy, "wait_for_all", return_value={1: {"status": "success", "history": {}}}), \
                 patch.object(common, "_copy_videos", return_value=True):
                render_h3_videos(
                    WF_DIR / "video" / "h3_pika_ref2va_mv_api.json",
                    [{"shot_id": 1, "duration": 4, "no_anchor": True,
                      "narration": "一句歌词", "h3_motion_prompt": "Dust drifts."}],
                    frames, output, project={"music": {"lyrics": "[verse]\n一句歌词"}},
                    video_mode="pika_ref2va", reference_audio_path=song, reference_audio_relation="fully_copy",
                )
            slice_audio.assert_called_once()
            director = next(n for n in captured[0][1].values() if n["class_type"] == "MiniMaxH3Director")
            segment = json.loads(director["inputs"]["timeline_data"])["segments"][0]
            self.assertEqual(segment["refAudios"][0]["audioFile"], "audio.wav")
            self.assertIn("The cue belongs to the recording alone", segment["prompt"])
            self.assertNotIn("(S1)", segment["prompt"])

    def test_batched_videos_upload_first_and_map_to_shot_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            keyframes, out_dir, comfy_out = root / "keyframes", root / "out", root / "comfy_out"
            for d in (keyframes, out_dir, comfy_out / "video"):
                d.mkdir(parents=True, exist_ok=True)
            (keyframes / "001.png").write_bytes(b"png")
            (comfy_out / "video" / "001_00001.mp4").write_bytes(b"mp4")
            captured = {}

            def fake_queue(tasks):
                captured["tasks"] = list(tasks)
                return {1: {"prompt_id": "p1", "error": None}}

            history = _history("videos", "001_00001.mp4", "video")
            with patch.object(comfy, "COMFY_OUTPUT_DIR", comfy_out), \
                 patch.object(comfy, "upload_image", return_value="001.png") as upload, \
                 patch.object(comfy, "queue_prompts", side_effect=fake_queue), \
                 patch.object(comfy, "wait_for_all", return_value={1: {
                     "status": "success", "prompt_id": "p1", "error": None,
                     "history": history["p1"],
                 }}):
                status = render_h3_videos(
                    WF_DIR / "video" / "h3_api_mv.json",
                    [{"shot_id": 1, "duration": 4, "h3_motion_prompt": "pan"}],
                    keyframes, out_dir, label="MV 视频",
                )
            self.assertEqual(status, {1: "success"})
            self.assertTrue((out_dir / "shot_001.mp4").exists())
            upload.assert_called_once()
            save_node = next(n for n in captured["tasks"][0][1].values()
                             if n["class_type"] == "SaveVideo")
            self.assertEqual(save_node["inputs"]["filename_prefix"], "video/001_")


class BatchedTtsTests(unittest.TestCase):
    def test_build_workflow_rewrites_linked_text_and_prefix(self):
        base = json.loads((WF_DIR / "audio" / "tts_qwen3_api.json").read_text(encoding="utf-8"))
        wf = run_comic._build_qwen3_workflow(base, 3, "台词", "温柔", 123)
        self.assertEqual(wf["10"]["inputs"]["text"], "台词")
        self.assertEqual(wf["11"]["inputs"]["text"], "温柔")
        self.assertEqual(wf["14"]["inputs"]["seed"], 123)
        self.assertEqual(wf["12"]["inputs"]["filename_prefix"], "audio/tts_003")

    def test_batched_tts_copies_audio_by_key(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            tts_dir, comfy_out = root / "tts", root / "comfy_out"
            tts_dir.mkdir()
            (comfy_out / "audio").mkdir(parents=True)
            (comfy_out / "audio" / "tts_001_00001.flac").write_bytes(b"flac")
            captured = {}

            def fake_queue(tasks):
                captured["tasks"] = list(tasks)
                return {1: {"prompt_id": "p1", "error": None}}

            history = _history("audio", "tts_001_00001.flac", "audio")
            with patch.object(run_comic, "COMFY_OUTPUT_DIR", comfy_out), \
                 patch.object(run_comic, "queue_prompts", side_effect=fake_queue), \
                 patch.object(run_comic, "wait_for_all", return_value={1: {
                     "status": "success", "prompt_id": "p1", "error": None,
                     "history": history["p1"],
                 }}):
                base = json.loads((WF_DIR / "audio" / "tts_qwen3_api.json").read_text(encoding="utf-8"))
                outcome = run_comic._qwen3_tts_batch(
                    base, [(1, "台词", "温柔", 123)], tts_dir
                )
            self.assertEqual(outcome, {1: True})
            self.assertTrue((tts_dir / "voice_001.flac").exists())
            self.assertEqual(captured["tasks"][0][0], 1)


    def test_builder_writes_the_resolved_speaker(self):
        base = json.loads((WF_DIR / "audio" / "tts_qwen3_custom_api.json").read_text(encoding="utf-8"))
        wf = run_comic._build_qwen3_workflow(base, 3, "台词", "温柔", 123, "Uncle_Fu")
        node = next(n for n in wf.values() if n["class_type"] == "Qwen3CustomVoice")
        self.assertEqual(node["inputs"]["speaker"], "Uncle_Fu")

    def test_voice_stage_forwards_per_speaker_preset(self):
        # 模板里 speaker 是写死的 Serena；不透明就把旁白也念成女声
        with tempfile.TemporaryDirectory() as tmp:
            tts_dir = Path(tmp) / "tts"
            tts_dir.mkdir()
            captured = {}

            def fake_batch(base_wf, tasks, out_dir):
                (out_dir / "voice_001.flac").write_bytes(b"flac")
                captured["tasks"] = list(tasks)
                return {task[0]: True for task in tasks}

            project = {"tts_enabled": True, "voice_seed": 880000}
            shots = [{"shot_id": 1, "duration": 5.0, "speaker": "旁白", "narration": "夜色沉沉。"}]
            with patch.object(run_comic, "TTS_QWEN3_WF_PATH", WF_DIR / "audio" / "tts_qwen3_custom_api.json"), \
                 patch.object(run_comic, "_qwen3_tts_batch", side_effect=fake_batch), \
                 patch.object(run_comic, "media_dur", return_value=3.0), \
                 patch.object(run_comic, "stage_banner", return_value=""):
                run_comic.step1b_generate_voices(project, shots, Path(tmp))
            self.assertEqual(captured["tasks"][0][4], "Uncle_Fu")

    def test_project_voice_presets_override_the_defaults(self):
        with tempfile.TemporaryDirectory() as tmp:
            tts_dir = Path(tmp) / "tts"
            tts_dir.mkdir()
            captured = {}

            def fake_batch(base_wf, tasks, out_dir):
                (out_dir / "voice_001.flac").write_bytes(b"flac")
                captured["tasks"] = list(tasks)
                return {task[0]: True for task in tasks}

            project = {"tts_enabled": True, "voice_presets": {"旁白": "Dylan"}}
            shots = [{"shot_id": 1, "duration": 5.0, "speaker": "旁白", "narration": "夜色沉沉。"}]
            with patch.object(run_comic, "TTS_QWEN3_WF_PATH", WF_DIR / "audio" / "tts_qwen3_custom_api.json"), \
                 patch.object(run_comic, "_qwen3_tts_batch", side_effect=fake_batch), \
                 patch.object(run_comic, "media_dur", return_value=3.0), \
                 patch.object(run_comic, "stage_banner", return_value=""):
                run_comic.step1b_generate_voices(project, shots, Path(tmp))
            self.assertEqual(captured["tasks"][0][4], "Dylan")


if __name__ == "__main__":
    unittest.main()
