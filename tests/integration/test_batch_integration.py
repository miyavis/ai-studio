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


if __name__ == "__main__":
    unittest.main()
