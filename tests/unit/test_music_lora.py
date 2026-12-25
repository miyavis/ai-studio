"""Synthetic native PEFT headers and silent fixture only; no inference."""
from copy import deepcopy
import hashlib
import json
import math
from pathlib import Path
import shutil
import tempfile
import unittest

from ai_studio.core import music
from ai_studio.core.music import graphs, lora
from ai_studio.core.music.config import ROUTES, intent
from tests.unit.test_music_candidates import FakeComfy, _capabilities, _project, _wav

_NATIVE = b"""if isinstance(model, comfy.model_base.ACEStep15):
    for k in sdk:
        if k.startswith("diffusion_model.decoder."):
            key_map["base_model.model.{}".format(k)] = k
"""


def fake_weights(path, tensors):
    offset = 0
    header = {}
    for name, shape in tensors.items():
        end = offset + math.prod(shape) * 4
        header[name] = {"dtype": "F32", "shape": list(shape), "data_offsets": [offset, end]}
        offset = end
    raw = json.dumps(header).encode()
    path.parent.mkdir(parents=True, exist_ok=True)
    data = len(raw).to_bytes(8, "little") + raw + b"\0" * offset
    path.write_bytes(data)
    return hashlib.sha256(data).hexdigest()


class MusicLoraTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.adapter = self.root / "models" / "loras" / "original-style.safetensors"
        self.route = ROUTES["ace-step-turbo"]
        self.base = self.root / "models" / self.route.weights[0]
        self.target = "base_model.model.layers.0.self_attn.q_proj"
        sha = fake_weights(self.adapter, {self.target + ".lora_A.weight": [2, 4],
                                          self.target + ".lora_B.weight": [8, 2]})
        fake_weights(self.base, {"model.diffusion_model.decoder.layers.0.self_attn.q_proj.weight": [8, 4]})
        self.folders = [{"name": "loras", "folders": [str(self.adapter.parent)]},
                        {"name": "checkpoints", "folders": [str(self.base.parent)]}]
        self.pin = {"name": self.adapter.name, "sha256": sha, "strength": 0.5, "base_route": "ace-step-turbo",
                    "authorize_original_style": True, "accept_adapter_license": True}
        self.p = _project()
        self.p["music"]["lora"] = self.pin
        self.project = self.root / "project.json"
        self.project.write_text(json.dumps(self.p), encoding="utf-8")

    def proof(self):
        return lora.verify(self.folders, self.route, self.pin, _NATIVE)

    def test_exact_pin_and_native_model_patch(self):
        p = intent(self.p, "ace-step-turbo", "song")
        graph = graphs.compile_graph(p, 17, "test")
        self.assertEqual({"class_type": "LoraLoaderModelOnly",
                          "inputs": {"model": ["1", 0], "lora_name": self.pin["name"], "strength_model": 0.5}},
                         graph["10"])
        self.assertEqual(["10", 0], graph["4"]["inputs"]["model"])
        self.assertEqual(["4", 0], graph["8"]["inputs"]["model"])
        graphs.validate_live(graph, _capabilities(graph))
        caps = _capabilities(graph)
        caps["LoraLoaderModelOnly"]["input"]["required"]["lora_name"] = ["STRING"]
        with self.assertRaisesRegex(music.MusicError, "实际 LoRA"):
            graphs.validate_live(graph, caps)
        del caps["LoraLoaderModelOnly"]
        with self.assertRaisesRegex(music.MusicError, "缺少"):
            graphs.validate_live(graph, caps)
        self.assertEqual(self.pin["sha256"], self.proof()["adapter_sha256"])
        self.assertEqual(1, self.proof()["matched_targets"])

    def test_wrong_route_and_invalid_pin_fail_closed(self):
        for field, invalid in (("strength", 0), ("strength", True), ("strength", float("nan")),
                               ("strength", 1.1), ("name", "../adapter.safetensors"),
                               ("name", "pickle.pt"), ("base_route", "ace-step-xl-sft"),
                               ("authorize_original_style", False), ("accept_adapter_license", False)):
            with self.subTest(field=field, invalid=invalid):
                p = deepcopy(self.p)
                p["music"]["lora"][field] = invalid
                with self.assertRaises(music.MusicError):
                    intent(p, "ace-step-turbo", "song")
        for route in ("ace-step-xl-turbo", "ace-step-xl-sft", "ace-music-flash", "minimax-music-3"):
            with self.assertRaises(music.MusicError):
                intent(self.p, route, "song")

    def test_base_dimension_and_authorized_sha(self):
        fake_weights(self.base, {"model.diffusion_model.decoder.layers.0.self_attn.q_proj.weight": [16, 4]})
        with self.assertRaisesRegex(music.MusicError, "基座维度"):
            self.proof()
        self.adapter.write_bytes(self.adapter.read_bytes()[:-1] + b"\x01")
        with self.assertRaisesRegex(music.MusicError, "SHA-256"):
            self.proof()

    def test_duplicate_model_roots_and_unsupported_mapping(self):
        alternate = self.root / "duplicate"
        alternate.mkdir()
        shutil.copyfile(self.adapter, alternate / self.adapter.name)
        self.folders[0]["folders"].append(str(alternate))
        with self.assertRaisesRegex(music.MusicError, "多个模型目录"):
            self.proof()
        with self.assertRaisesRegex(music.MusicError, "未证明"):
            lora.verify(self.folders, self.route, self.pin, b"# generic loader present")

    def test_non_peft_tensor_or_incomplete_pairs_rejected(self):
        self.pin["sha256"] = fake_weights(self.adapter, {self.target + ".lora_A.weight": [2, 4]})
        with self.assertRaisesRegex(music.MusicError, "矩阵配对"):
            self.proof()
        self.pin["sha256"] = fake_weights(self.adapter, {"arbitrary.clip.weight": [2, 4]})
        with self.assertRaisesRegex(music.MusicError, "仅支持官方"):
            self.proof()

    @unittest.skipUnless(shutil.which("ffprobe") and shutil.which("ffmpeg"), "FFmpeg tools required")
    def test_preflight_render_receipt_and_stale_approval(self):
        import subprocess
        wav = self.root / "fixture.wav"
        _wav(wav)
        flac = self.root / "fixture.flac"
        subprocess.run(["ffmpeg", "-v", "error", "-i", str(wav), str(flac), "-y"], timeout=10, check=True)
        graph = graphs.compile_graph(intent(self.p, self.pin["base_route"], "song"), 1, "test")
        fake = FakeComfy(graph, flac.read_bytes())
        fake.verify_lora = lambda route, pin: lora.verify(self.folders, route, pin, _NATIVE)
        check = music.preflight(self.root, self.pin["base_route"], seed=1, api=fake)
        self.assertFalse(fake.posts)
        self.assertEqual(1, check["lora_evidence"]["matched_targets"])
        kwargs = {"confirm_original": True, "accept_license": True, "api": fake, "seed": 1}
        row = music.render(self.root, self.pin["base_route"], **kwargs)
        self.assertEqual(self.pin, row["lora"])
        self.assertEqual(check["recipe_sha256"], row["recipe_sha256"])
        self.assertEqual(self.pin["sha256"], row["lora_evidence"]["adapter_sha256"])
        music.approve(self.root, row["candidate_id"], row["sha256"])
        self.adapter.write_bytes(self.adapter.read_bytes()[:-1] + b"\x01")
        with self.assertRaisesRegex(music.MusicError, "SHA-256"):
            music.render(self.root, self.pin["base_route"], **kwargs)
        self.assertEqual(row["candidate_id"], music.selected_track(self.root)["candidate_id"])
        self.p["music"]["lora"]["strength"] = 0.7
        self.project.write_text(json.dumps(self.p))
        self.assertTrue(music.status(self.root)["candidates"][0]["stale"])
        with self.assertRaisesRegex(music.MusicError, "旧定稿失效"):
            music.selected_track(self.root)
        self.assertEqual(1, len(fake.posts))
