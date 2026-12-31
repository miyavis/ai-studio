"""ComfyUI rewrites integral inputs on actual FLOAT sockets before queue/history."""
from copy import deepcopy
import unittest

from ai_studio.core.asset_tasks.ledger import storage
from ai_studio.core.asset_tasks.recovery import _history as asset_history
from ai_studio.core.music.comfy_api import history_status
from ai_studio.core.production.durable import history_state


def node(cls, **inputs):
    return {"class_type": cls, "inputs": inputs}


def fixture(graph, sink, cls):
    graph = graph | {sink: node(cls, filename_prefix="production_demo", format="flac")}
    history = {"prompt": [0, "job", deepcopy(graph)],
               "status": {"status_str": "success", "completed": True},
               "outputs": {sink: {"images": [{"filename": "production_demo_0001.png", "type": "output"}]}}}
    binding = {"graph_sha256": storage.sha(storage.encoded(graph)), "output_prefix": "production_demo"}
    return history, binding


class NumericHistoryTests(unittest.TestCase):
    def test_visual_history_mixed_int_float_recover_exact_receipt(self):
        graph = {"14": node("ModelSamplingAuraFlow", shift=3),
                 "10": node("KSampler", cfg=1.0, denoise=1, seed=123)}
        h, r = fixture(graph, "7", "SaveImage")
        h["prompt"][2]["14"]["inputs"]["shift"] = 3.0
        h["prompt"][2]["10"]["inputs"]["denoise"] = 1.0
        r.update(job_id="job", output_node="7", media_type="image", output_key="images")
        original = storage.encoded(h)
        self.assertEqual(history_state(h, r), h["status"])
        self.assertEqual(asset_history(h, r), h["status"])
        self.assertEqual(storage.encoded(h), original)  # history must remain unchanged
        for node_id, key, value in [("14", "shift", 4.0), ("14", "shift", True),
                                     ("14", "shift", "3"), ("10", "seed", 123.0),
                                     ("10", "denoise", ["1", 0]), ("7", "filename_prefix", "other")]:
            with self.subTest(node=node_id, field=key, value=value):
                tampered = deepcopy(h)
                tampered["prompt"][2][node_id]["inputs"][key] = value
                with self.assertRaises(ValueError):
                    history_state(tampered, r)
        wrong = deepcopy(h); wrong["prompt"][1] = "other"
        with self.assertRaises(ValueError):
            history_state(wrong, r)

    def test_native_music_accepts_observed_ace_float_coercions(self):
        g = {"4": node("ModelSamplingAuraFlow", shift=3),
             "5": node("TextEncodeAceStepAudio1.5", cfg_scale=2, min_p=0, temperature=.85, bpm=72),
             "8": node("KSampler", cfg=1, denoise=1, seed=123)}
        h, r = fixture(g, "90", "SaveAudioAdvanced")
        r["prompt_id"] = "job"
        for i, k in [("4", "shift"), ("5", "cfg_scale"), ("5", "min_p"), ("8", "cfg"), ("8", "denoise")]:
            h["prompt"][2][i]["inputs"][k] = float(g[i]["inputs"][k])
        self.assertEqual(history_status(h, r), h["status"])

    def test_unknown_numeric_socket_cannot_recover_receipt(self):
        h, r = fixture({"4": node("UnrecognizedCustomNode", cfg=1)}, "7", "SaveVideo")
        r.update(job_id="job", output_node="7", media_type="video", output_key="videos")
        h["prompt"][2]["4"]["inputs"]["cfg"] = 1.0
        with self.assertRaises(ValueError):
            history_state(h, r)

    def test_bounded_preimage_and_negative_zero_are_not_normalized(self):
        from ai_studio.core.comfy.history_identity import graph_matches
        g = {str(i): node("KSampler", cfg=1) for i in range(11)}
        normal = {str(i): node("KSampler", cfg=1.0) for i in range(11)}
        digest = storage.sha(storage.encoded(g))
        self.assertFalse(graph_matches(normal, digest))
        self.assertTrue(graph_matches(g, digest))  # exact digest always wins
        g = {"5": node("TextEncodeAceStepAudio1.5", min_p=0)}
        digest = storage.sha(storage.encoded(g))
        for value in (-0.0, False, "0", ["0", 0]):
            self.assertFalse(graph_matches({"5": node("TextEncodeAceStepAudio1.5", min_p=value)}, digest))

    def test_dialogue_history_binds_exact_graph_and_output_after_float_coercion(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from unittest.mock import patch
        from ai_studio.core.comfy.runner.video_dialogue import _json
        from ai_studio.core.comfy.runner.video_dialogue_finish import _history
        plan = {"plan_id": "a" * 64}
        name = plan["plan_id"][:24] + "_00001_.mp4"
        g = {"12": node("MiniMaxH3Director", frame_rate=24, shift_audio=3, shift_video=12, cfg=1.0, seed=8),
             "25": node("LoraLoaderModelOnly", strength_model=1),
             "7": node("SaveVideo", filename_prefix="dialogue_take/" + plan["plan_id"][:24])}
        h = {"prompt": [1, "job", deepcopy(g)], "status": {"status_str": "success", "completed": True},
             "outputs": {"7": {"videos": [{"type": "output", "subfolder": "dialogue_take", "filename": name}]}}}
        for i, k in [("12", "frame_rate"), ("12", "shift_audio"), ("12", "shift_video"), ("25", "strength_model")]:
            h["prompt"][2][i]["inputs"][k] = float(g[i]["inputs"][k])
        endpoint = "http://127.0.0.1:8188"
        with TemporaryDirectory() as tmp:
            out = Path(tmp).resolve(); (out / "dialogue_take").mkdir()
            path = out / "dialogue_take" / name
            path.write_bytes(b"fixture")
            scope = "ai_studio.core.comfy.runner.video_dialogue_finish.client."
            with (patch(scope + "endpoint", return_value=endpoint), patch(scope + "output_dir", return_value=out),
                  patch(scope + "_get_json", return_value={"job": h})):
                self.assertEqual(_history(plan, "job", _json(g), endpoint), path)
                h["prompt"][2]["12"]["inputs"]["seed"] = 8.0
                with self.assertRaises(ValueError):
                    _history(plan, "job", _json(g), endpoint)
                h["prompt"][2]["12"]["inputs"]["seed"] = 8
                h["outputs"]["7"]["videos"][0]["filename"] = "other.mp4"
                with self.assertRaises(ValueError):
                    _history(plan, "job", _json(g), endpoint)
