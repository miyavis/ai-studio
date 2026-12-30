"""Static Pika compatibility and mocked dispatch tests; never queue a real job."""
import copy
import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

from ai_studio.core.comfy import client as comfy
from ai_studio.core.comfy.runner import video_graph
from ai_studio.core.cache import render as render_cache
from ai_studio.core.comfy import runner as wr


WORKFLOWS = Path(__file__).resolve().parents[2] / "workflows" / "video"
TEMPLATES = ("h3_pika_ref2va_api.json", "h3_pika_ref2va_mv_api.json")
TASK = "r2v-local"


def workflow(name=TEMPLATES[0]):
    return json.loads((WORKFLOWS / name).read_text(encoding="utf-8"))


def schema(graph):
    info = {n["class_type"]: {"input": {}} for n in graph.values()}
    info["MiniMaxH3Director"]["input"] = {
        "required": {"task_type": [["i2v-local", TASK]]},
        "optional": {"cache_frames_codec": [["raw", "ffv1"]]},
    }
    info["UNETLoader"]["input"]["required"] = {
        "unet_name": [[graph["1"]["inputs"]["unet_name"]]],
    }
    info["SaveVideo"]["input"] = {
        "required": {"format": ["COMFY_DYNAMICCOMBO_V3", {"options": [
            {"key": "auto", "inputs": {"required": {
                "codec": ["COMFY_DYNAMICCOMBO_V3", {"options": [{"key": "auto"}]}],
            }}},
            {"key": "mp4"},
        ]}]},
        "optional": {"codec": [["auto", "h264"]]},
    }
    return info


class PikaPreflightTests(unittest.TestCase):
    def test_templates_match_live_codec_options(self):
        for name in TEMPLATES:
            with self.subTest(name=name):
                graph = workflow(name)
                self.assertEqual(graph["12"]["inputs"]["cache_frames_codec"], "raw")
                self.assertEqual(video_graph._pika_workflow_preflight(graph, schema(graph)), TASK)

    def test_missing_model_and_node_are_actionable(self):
        graph = workflow()
        missing_model = schema(graph)
        missing_model["UNETLoader"]["input"]["required"]["unet_name"] = [[]]
        with self.assertRaisesRegex(RuntimeError, r"UNETLoader\.unet_name"):
            video_graph._pika_workflow_preflight(graph, missing_model)
        missing_node = schema(graph)
        del missing_node["LoraLoaderModelOnly"]
        with self.assertRaisesRegex(RuntimeError, "LoraLoaderModelOnly"):
            video_graph._pika_workflow_preflight(graph, missing_node)

    def test_dynamic_options_validate_selected_scoped_field(self):
        graph = workflow()
        info = schema(graph)
        bad = copy.deepcopy(graph)
        bad["7"]["inputs"]["format.codec"] = "h264"
        with self.assertRaisesRegex(RuntimeError, r"SaveVideo\.format\.codec"):
            video_graph._pika_workflow_preflight(bad, info)
        bad = copy.deepcopy(graph)
        bad["7"]["inputs"]["format"] = "unknown"
        with self.assertRaisesRegex(RuntimeError, r"SaveVideo\.format"):
            video_graph._pika_workflow_preflight(bad, info)

    def test_v3_combo_options_validate_and_support_director_task(self):
        graph = workflow()
        info = schema(graph)
        info["MiniMaxH3Director"]["input"]["required"]["task_type"] = [
            "COMBO", {"options": ["i2v-local", TASK]}]
        info["UNETLoader"]["input"]["required"]["unet_name"] = [
            "COMBO", {"options": [graph["1"]["inputs"]["unet_name"]]}]
        self.assertEqual(video_graph._pika_workflow_preflight(graph, info), TASK)
        info["UNETLoader"]["input"]["required"]["unet_name"][1]["options"] = ["not-installed"]
        with self.assertRaisesRegex(RuntimeError, r"UNETLoader\.unet_name"):
            video_graph._pika_workflow_preflight(graph, info)

    def test_dynamic_branch_required_field_cannot_be_omitted(self):
        graph = workflow()
        info = schema(graph)
        del graph["7"]["inputs"]["format.codec"]
        with self.assertRaisesRegex(RuntimeError, r"SaveVideo\.format\.codec"):
            video_graph._pika_workflow_preflight(graph, info)

    def test_dynamic_branch_required_literal_cannot_be_omitted(self):
        graph = workflow()
        info = schema(graph)
        selected = info["SaveVideo"]["input"]["required"]["format"][1]["options"][0]
        selected["inputs"]["required"]["quality"] = ["FLOAT", {"default": 18.0}]
        selected["inputs"]["optional"] = {"optional_quality": ["FLOAT", {"default": 20.0}]}
        with self.assertRaisesRegex(RuntimeError, r"SaveVideo\.format\.quality"):
            video_graph._pika_workflow_preflight(graph, info)
        graph["7"]["inputs"]["format.quality"] = 18.0
        self.assertEqual(video_graph._pika_workflow_preflight(graph, info), TASK)

    def test_required_combo_cannot_be_omitted(self):
        graph = workflow()
        info = schema(graph)
        del graph["7"]["inputs"]["format"]
        with self.assertRaisesRegex(RuntimeError, r"SaveVideo\.format"):
            video_graph._pika_workflow_preflight(graph, info)

    def test_legacy_format_and_no_declared_cache_option_are_accepted(self):
        graph = workflow()
        info = schema(graph)
        info["SaveVideo"]["input"]["required"]["format"] = [["auto", "mp4"]]
        del info["MiniMaxH3Director"]["input"]["optional"]["cache_frames_codec"]
        self.assertEqual(video_graph._pika_workflow_preflight(graph, info), TASK)

    def test_missing_r2v_task_blocks_preflight(self):
        graph = workflow()
        info = schema(graph)
        info["MiniMaxH3Director"]["input"]["required"]["task_type"] = [["i2v-local"]]
        with self.assertRaisesRegex(RuntimeError, "r2v"):
            video_graph._pika_workflow_preflight(graph, info)

    def test_bad_codec_stops_all_shots_before_upload_or_queue(self):
        graph = workflow()
        info = schema(graph)
        graph["12"]["inputs"]["cache_frames_codec"] = ""
        with tempfile.TemporaryDirectory() as tmp, redirect_stdout(io.StringIO()) as log:
            root = Path(tmp)
            wf = root / "workflow.json"
            wf.write_text(json.dumps(graph), encoding="utf-8")
            shots = [{"shot_id": i, "duration": 4, "h3_motion_prompt": "Camera holds."}
                     for i in (1, 2)]
            for i in (1, 2):
                (root / f"{i:03d}.png").write_bytes(b"test fixture (not uploaded)")
            with patch.object(comfy, "endpoint", return_value="http://127.0.0.1:8188"), \
                 patch.object(comfy, "_get_json", return_value=info) as fetch, \
                 patch.object(comfy, "upload_image") as upload, \
                 patch.object(comfy, "queue_prompts") as queue:
                result = wr.render_h3_videos(wf, shots, root, root, video_mode="pika_ref2va")
            self.assertEqual(result, {1: "failed", 2: "failed"})
            fetch.assert_called_once()
            upload.assert_not_called()
            queue.assert_not_called()
            self.assertIn("MiniMaxH3Director.cache_frames_codec", log.getvalue())

    def test_cache_hits_do_not_query_server(self):
        with tempfile.TemporaryDirectory() as tmp, redirect_stdout(io.StringIO()):
            root = Path(tmp)
            (root / "001.png").write_bytes(b"test fixture (not uploaded)")
            shots = [{"shot_id": 1, "duration": 4, "h3_motion_prompt": "Camera holds."}]
            with patch.object(video_graph, "pika_task_type") as preflight, \
                 patch.object(render_cache, "is_fresh", return_value=True):
                result = wr.render_h3_videos(WORKFLOWS / TEMPLATES[0], shots, root, root,
                                             video_mode="pika_ref2va")
            self.assertEqual(result, {1: "skipped"})
            preflight.assert_not_called()


if __name__ == "__main__":
    unittest.main()
