"""Tests for structural ControlNet binding and live capability fail-closed checks."""

import copy
import hashlib
import json
from pathlib import Path
import unittest

from ai_studio.core.production.control_compat import (
    CONTROL_NODES,
    validate_control_canvas,
    validate_control_capabilities,
    validate_control_graph,
)


BASE = Path(__file__).resolve().parents[2]
TEMPLATE = BASE / "workflows/image/production_control_qwen_fun_api.json"
EXAMPLE = BASE / "examples/production-control/project.json"
OUT = {"node": "8", "key": "images", "media_type": "image"}
INT8 = "qwen_image_2.1_fun_controlnet_union_int8_convrot.safetensors"
BF16 = "qwen_image_2.1_fun_controlnet_union_bf16.safetensors"
PATCH_MODULE = "comfy_extras.nodes_model_patch"


def capability(names):
    return {
        "ZImageFunControlnet": {
            "python_module": PATCH_MODULE,
            "description": "Applies a Z-Image or Qwen Image 2.1 Fun ControlNet.",
        },
        "ModelPatchLoader": {
            "python_module": PATCH_MODULE,
            "input": {"required": {"name": [names]}},
        },
    }


class TestStructuralControl(unittest.TestCase):
    def setUp(self):
        self.graph = json.loads(TEMPLATE.read_text(encoding="utf-8"))

    def validate(self, kind="pose", *, node="9"):
        return validate_control_graph(self.graph, OUT, {kind: {"node": node, "input": "image"}},
                                      {kind: {"width": 720, "height": 1280}})

    def test_all_modes_bind_one_prepared_control_map(self):
        self.assertEqual(CONTROL_NODES, {"ZImageFunControlnet", "ModelPatchLoader"})
        for kind in ("pose", "depth", "canny"):
            with self.subTest(kind=kind):
                self.assertEqual(self.validate(kind), {kind})

    def test_template_and_examples_keep_explicit_bindings(self):
        example = json.loads(EXAMPLE.read_text(encoding="utf-8"))
        workflows = example["production"]["workflows"]
        self.assertEqual(len(workflows), 3)
        # Example pin describes repository LF bytes. Windows line endings may differ.
        pin = hashlib.sha256(TEMPLATE.read_bytes().replace(b"\r\n", b"\n")).hexdigest()
        for shot in example["shots"]:
            settings = shot["production"]
            kind, = settings["assets"]["controls"]
            route = workflows[settings["workflow"]]
            self.assertEqual(route["sha256"], pin)
            self.assertEqual(Path(route["path"]).name, TEMPLATE.name)
            self.assertEqual(route["output"], OUT)
            self.assertEqual(route["bindings"][kind], {"node": "9", "input": "image"})
            self.assertEqual(set(route["bindings"]) & {"pose", "depth", "canny"}, {kind})

    def test_zero_strength_or_empty_schedule_cannot_be_claimed_as_control(self):
        fields = self.graph["11"]["inputs"]
        for changes in ({"strength": 0}, {"strength": False}, {"strength": float("nan")},
                        {"start_percent": 0.75, "end_percent": 0.1},
                        {"start_percent": 1, "end_percent": 1}):
            with self.subTest(changes=changes):
                original = fields.copy()
                fields.update(changes)
                with self.assertRaisesRegex(ValueError, "strength|sampling window"):
                    self.validate()
                fields.update(original)

    def test_disconnected_map_or_patch_is_rejected(self):
        self.graph["11"]["inputs"]["image"] = ["7", 0]
        with self.assertRaisesRegex(ValueError, "approved.*control map"):
            self.validate()
        self.graph["11"]["inputs"]["image"] = ["9", 0]
        self.graph["6"]["inputs"]["model"] = ["1", 0]
        with self.assertRaisesRegex(ValueError, "sampler"):
            self.validate()

    def test_patch_loader_is_not_a_general_escape_hatch(self):
        for name in ("placeholder.safetensors", "../" + INT8, "https://x/" + INT8,
                     r"C:\models\\" + INT8, "control_v11p_sd15_canny_fp16.safetensors"):
            self.graph["10"]["inputs"]["name"] = name
            with self.subTest(name=name), self.assertRaisesRegex(ValueError, "supported Qwen.*patch"):
                self.validate()
        self.graph["10"]["inputs"]["name"] = BF16
        self.assertEqual(self.validate(), {"pose"})
        self.graph["11"]["inputs"]["model"] = ["2", 0]
        with self.assertRaisesRegex(ValueError, "Qwen Image 2.1 base"):
            self.validate()

    def test_single_mode_and_no_implicit_inpainting(self):
        with self.assertRaisesRegex(ValueError, "exactly one"):
            validate_control_graph(self.graph, OUT, {}, {})
        with self.assertRaisesRegex(ValueError, "exactly one"):
            validate_control_graph(self.graph, OUT, {}, {"pose": {}, "depth": {}})
        self.graph["11"]["inputs"]["mask"] = ["9", 1]
        with self.assertRaisesRegex(ValueError, "separate repair"):
            self.validate()

    def test_patch_requires_exact_approved_dimensions(self):
        validate_control_canvas(self.graph, {"pose": {"width": 720, "height": 1280}})
        with self.assertRaisesRegex(ValueError, "720x1280"):
            validate_control_canvas(self.graph, {"pose": {"width": 1280, "height": 720}})
        self.graph["5"]["inputs"].update(width=960, height=544)
        validate_control_canvas(self.graph, {"depth": {"width": 960, "height": 544}})
        self.graph["5"]["inputs"]["width"] = 961
        with self.assertRaisesRegex(ValueError, "multiples of 16"):
            validate_control_canvas(self.graph, {"depth": {"width": 961, "height": 544}})

    def test_missing_exact_model_or_qwen_support_blocks(self):
        with self.assertRaisesRegex(ValueError, r"Missing Qwen Image 2.1.*models/model_patches"):
            validate_control_capabilities(capability([]), self.graph)
        with self.assertRaisesRegex(ValueError, r"Missing Qwen Image 2.1"):
            validate_control_capabilities(capability([BF16]), self.graph)
        validate_control_capabilities(capability([INT8]), self.graph)
        combo = capability([INT8])
        combo["ModelPatchLoader"]["input"]["required"]["name"] = ["COMBO", {"options": [INT8]}]
        validate_control_capabilities(combo, self.graph)
        combo["ModelPatchLoader"]["input"] = None
        with self.assertRaisesRegex(ValueError, "Missing Qwen Image 2.1"):
            validate_control_capabilities(combo, self.graph)
        caps = capability([INT8])
        caps["ZImageFunControlnet"].update(description="Applies a Z-Image Fun ControlNet.")
        with self.assertRaisesRegex(ValueError, "advertise Qwen Image 2.1"):
            validate_control_capabilities(caps, self.graph)
        caps = capability([INT8])
        caps["ModelPatchLoader"]["python_module"] = "custom_nodes.override"
        with self.assertRaisesRegex(ValueError, "built-in Load Model Patch"):
            validate_control_capabilities(caps, self.graph)

    def test_known_sd15_to_known_qwen_conflict_is_explicit(self):
        self.graph.pop("10")
        self.graph["11"] = {
            "class_type": "ControlNetApplyAdvanced",
            "inputs": {"control_net": ["10", 0], "positive": ["4", 0], "negative": ["4", 1]},
        }
        self.graph["10"] = {"class_type": "ControlNetLoader",
                            "inputs": {"control_net_name": "control_v11p_sd15_openpose_fp16.safetensors"}}
        self.graph["6"]["inputs"].update(model=["1", 0], positive=["11", 0], negative=["11", 1])
        with self.assertRaisesRegex(ValueError, "SD1.5.*incompatible"):
            self.validate()

    def test_unclassified_generic_graph_unchanged(self):
        graph = copy.deepcopy(self.graph)
        graph.pop("10")
        graph.pop("11")
        graph["6"]["inputs"]["model"] = ["1", 0]
        self.assertEqual(validate_control_graph(graph, OUT, {}, {}), set())
        validate_control_capabilities({}, graph)



class TestNativeFunRepair(unittest.TestCase):
    def setUp(self):
        self.graph = json.loads((BASE / "workflows/image/production_qwen_fun_inpaint_api.json").read_text(encoding="utf8"))
        self.binds = {
            "source": {"node": "9", "input": "image"},
            "mask": {"node": "10", "input": "image"},
            "width": {"node": "5", "input": "width"},
            "height": {"node": "5", "input": "height"},
            "prompt": {"node": "4", "input": "prompt"},
        }
        self.assets = {name: {"width":720,"height":1280} for name in ("source","mask")}

    def validate(self):
        return validate_control_graph(self.graph, OUT, self.binds, self.assets)

    def test_native_binds_source_and_same_mask_to_patch_and_composite(self):
        self.assertEqual(self.validate(), {"mask"})
        validate_control_canvas(self.graph, self.assets, OUT)
        self.assertEqual(self.graph["4"]["inputs"]["images.image_1"], ["9", 0])

    def test_reject_wrong_source_mask_channel_or_unpatched_model(self):
        for node, field, value in (("13","inpaint_image",["7",0]),
                                   ("13","mask",["9",1]),
                                   ("10","channel","alpha"),
                                   ("6","model",["1",0])):
            with self.subTest(node=node, field=field):
                fields = self.graph[node]["inputs"]
                expected = fields[field]
                fields[field] = value
                with self.assertRaises(ValueError):
                    self.validate()
                fields[field] = expected

    def test_reject_composite_bypass_reversed_destination_and_offsets(self):
        for node, field, value in (("8","images",["7",0]),
                                   ("11","destination",["7",0]),
                                   ("11","source",["9",0]),
                                   ("11","mask",["9",1]),
                                   ("11","x",16),
                                   ("11","resize_source",False)):
            with self.subTest(node=node, field=field):
                fields = self.graph[node]["inputs"]
                expected = fields[field]
                fields[field] = value
                with self.assertRaises(ValueError):
                    self.validate()
                fields[field] = expected

    def test_reject_control_or_extra_ref_and_implicit_canvas(self):
        for key in ("pose", "ref_1"):
            self.assets[key] = {}
            with self.assertRaisesRegex(ValueError, "source.*mask"):
                self.validate()
            self.assets.pop(key)
        self.binds.pop("width")
        with self.assertRaisesRegex(ValueError, "explicit.*width"):
            self.validate()

    def test_source_and_mask_must_match_exact_native_canvas(self):
        self.assets["mask"]["height"] = 720
        with self.assertRaisesRegex(ValueError, "mask.*720x1280"):
            validate_control_canvas(self.graph, self.assets)
        self.assets["mask"]["height"] = 1280
        self.graph["5"]["inputs"]["height"] = 640
        with self.assertRaisesRegex(ValueError, "source.*720x640|mask.*720x640"):
            validate_control_canvas(self.graph, self.assets)

    def test_live_requires_native_inpainting_ports(self):
        caps = capability([INT8])
        with self.assertRaisesRegex(ValueError, "inpainting ports"):
            validate_control_capabilities(caps, self.graph)
        caps["ZImageFunControlnet"]["input"] = {
            "optional": {"inpaint_image": ["IMAGE"], "mask": ["MASK"]},
        }
        validate_control_capabilities(caps, self.graph)
        caps["ZImageFunControlnet"]["input"]["optional"]["mask"] = ["IMAGE"]
        with self.assertRaisesRegex(ValueError, "inpainting ports"):
            validate_control_capabilities(caps, self.graph)



class TestFunEncoderContract(unittest.TestCase):
    def test_incompatible_encoder_or_conditioning_chain_rejected_for_both_recipes(self):
        for native in (False, True):
            filename = "production_qwen_fun_inpaint_api.json" if native else TEMPLATE.name
            graph = json.loads((TEMPLATE.parent / filename).read_bytes())
            bindings = ({"source": {"node":"9","input":"image"}, "mask": {"node":"10","input":"image"},
                         "width":{"node":"5","input":"width"}, "height":{"node":"5","input":"height"}}
                        if native else {"pose":{"node":"9","input":"image"}})
            assets = {name: {"width":720,"height":1280} for name in
                      (("source","mask") if native else ("pose",))}
            def validate(candidate):
                return validate_control_graph(candidate, OUT, bindings, assets)
            self.assertEqual(validate(graph), {"mask" if native else "pose"})
            for node, field, value in (
                    ("2","clip_name","wrong_flux_clip.safetensors"),
                    ("2","clip_name","qwen3vl_4b_fp8_scaled.safetensors"),
                    ("2","type","flux2"),
                    ("4","vae",["1",0]),
                    ("4","clip",["3",0]),
                    ("6","positive",["4",1]),
                    ("6","negative",["4",0]),
                    ("6","negative",["14",1])):
                with self.subTest(native=native, node=node, field=field, value=value):
                    broken = copy.deepcopy(graph)
                    broken["14"] = copy.deepcopy(graph["4"])
                    broken[node]["inputs"][field] = value
                    with self.assertRaisesRegex(ValueError, "Qwen.*encoder|Qwen.*conditioning"):
                        validate(broken)
