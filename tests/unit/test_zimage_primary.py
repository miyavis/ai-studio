"""Z-Image primary still routes and strict Fun family checks."""
import copy
import json
import unittest
from pathlib import Path

from ai_studio.core.production.control_compat import (
    validate_control_graph, validate_control_canvas, validate_control_capabilities,
)

ROOT = Path(__file__).resolve().parents[2]
PATCH = "Z-Image-Turbo-Fun-Controlnet-Union-2.1-lite-2602-8steps.safetensors"
OUT = {"node": "8", "key": "images", "media_type": "image"}
PROMPT = {"prompt": {"node": "4", "input": "text"}}
BIND = {**PROMPT, "pose": {"node": "9", "input": "image"}}
ASSET = {"pose": {"width": 720, "height": 1280}}


class ZImagePrimary(unittest.TestCase):
    def graph(self, name="production_control_zimage_fun_api.json"):
        return json.loads((ROOT / "workflows/image" / name).read_bytes())

    def test_control_contract(self):
        graph = self.graph()
        self.assertEqual(validate_control_graph(graph, OUT, BIND, ASSET), {"pose"})
        validate_control_canvas(graph, ASSET, OUT)
        for node, field, val in (
            ("10", "name", "qwen_image_2.1_fun_controlnet_union_int8_convrot.safetensors"),
            ("1", "unet_name", "qwen_image_2.1_bf16.safetensors"),
            ("3", "vae_name", "qwen_image_2.1_vae_bf16.safetensors"),
            ("2", "type", "qwen_image"),
            ("6", "model", ["14", 0]),
            ("6", "cfg", 2.0),
            ("6", "steps", 40),
            ("14", "shift", 0),
            ("12", "text", "unreviewed negative prompt"),
        ):
            broken = copy.deepcopy(graph)
            broken[node]["inputs"][field] = val
            with self.subTest(node=node, field=field), self.assertRaises(ValueError):
                validate_control_graph(broken, OUT, BIND, ASSET)
        with self.assertRaises(ValueError):
            validate_control_graph(graph, OUT, BIND, {**ASSET, "ref_1": {}})

    def test_live_exact_patch(self):
        graph = self.graph()
        caps = {
            "ZImageFunControlnet": {"python_module": "comfy_extras.nodes_model_patch", "description": "Z-Image Fun ControlNet"},
            "ModelPatchLoader": {"python_module": "comfy_extras.nodes_model_patch", "input": {"required": {"name": [[PATCH]]}}},
        }
        validate_control_capabilities(caps, graph)
        caps["ModelPatchLoader"]["input"]["required"]["name"] = [[]]
        with self.assertRaisesRegex(ValueError, "Missing Z-Image"):
            validate_control_capabilities(caps, graph)

    def test_plain_still(self):
        graph = self.graph("production_zimage_t2i_api.json")
        self.assertEqual(validate_control_graph(graph, OUT, PROMPT, {}), set())
        with self.assertRaisesRegex(ValueError, "prompt"):
            validate_control_graph(graph, OUT, {}, {})
        self.assertEqual(graph["6"]["inputs"]["steps"], 8)
        validate_control_canvas(graph, {}, OUT)
        graph["5"]["inputs"]["width"] = 8192
        with self.assertRaisesRegex(ValueError, "2048"):
            validate_control_canvas(graph, {}, OUT)
        graph["5"]["inputs"]["width"] = 720
        graph["5"]["inputs"]["batch_size"] = True
        with self.assertRaisesRegex(ValueError, "batch size 1"):
            validate_control_canvas(graph, {}, OUT)
        graph["5"]["inputs"]["batch_size"] = 2
        with self.assertRaisesRegex(ValueError, "batch size 1"):
            validate_control_canvas(graph, {}, OUT)
        graph["2"]["inputs"]["type"] = "qwen_image"
        with self.assertRaises(ValueError):
            validate_control_graph(graph, OUT, PROMPT, {})

    def test_native_repair_mask_and_source(self):
        graph = self.graph("production_zimage_fun_inpaint_api.json")
        bindings = {k: {"node": n, "input": f} for k,n,f in (
            ("source","9","image"),("mask","10","image"),("width","5","width"),("height","5","height"))}
        bindings.update(PROMPT)
        assets = {"source": {"width":720,"height":1280}, "mask":{"width":720,"height":1280}}
        self.assertEqual(validate_control_graph(graph, OUT, bindings, assets), {"mask"})
        validate_control_canvas(graph, assets, OUT)
        graph["11"]["inputs"]["destination"] = ["7",0]
        with self.assertRaises(ValueError):
            validate_control_graph(graph, OUT, bindings, assets)
