"""Route the shipped API graphs, including negative wiring tests; no server or GPU."""
import copy
import hashlib
import io
import json
import tempfile
import unittest
from pathlib import Path

from PIL import Image
from ai_studio.core.production import routing
from ai_studio.core.production.assets import plan_assets
from tests.unit.test_qwen_visual_080 import fixture


class QwenVisualRoutes(unittest.TestCase):
    templates = Path(__file__).resolve().parents[2] / "workflows" / "image"

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.project, self.shot = fixture(self.root)
        self.settings = self.shot["production"]["assets"]

    def setup_route(self, filename, labels):
        self.graph = json.loads((self.templates / filename).read_text(encoding="utf-8"))
        self.binds = {"prompt":{"node":"4","input":"prompt"},
                      "seed":{"node":"6","input":"seed"},
                      **{name:{"node":str(9+i),"input":"image"} for i,name in enumerate(labels)}}
        self.wf = {"version":"0.7.1","path":"approved.json","bindings":self.binds,
                   "output":{"node":"8","key":"images","media_type":"image"}}
        self.project["production"].update(routes={"default":"chosen"}, workflows={"chosen":self.wf})

    def prepare(self):
        blob = json.dumps(self.graph).encode()
        (self.root / "approved.json").write_bytes(blob)
        self.wf["sha256"] = hashlib.sha256(blob).hexdigest()
        assets = plan_assets(self.project, self.shot, self.root)
        return routing._prepare(self.project, self.shot, self.root, assets, None)

    def test_all_shipped_slot_counts_and_dotted_ports(self):
        slots = self.settings["reference_slots"][:]
        for n in (2, 3, 4):
            with self.subTest(n=n):
                self.settings["reference_slots"] = slots[:n-1] + slots[-1:]
                self.setup_route(f"production_qwen_ref_{n}_api.json", [f"ref_{i}" for i in range(1,n+1)])
                plan, prepared = self.prepare()
                self.assertEqual(plan["status"], "ready", plan)
                graph = prepared[1]
                text = graph["4"]["inputs"]["prompt"]
                for i, slot in enumerate(self.settings["reference_slots"], 1):
                    self.assertIn(f"Image {i}", text)
                    self.assertIn(slot["role"], text)
                self.assertIn("Hero waits in the street.", text)
                routing._qwen_wire(graph)
                self.assertTrue(all(graph["4"]["inputs"][f"images.image_{i}"] == [str(8+i),0]
                                    for i in range(1,n+1)))

    def test_reordered_slots_or_static_prompt_block(self):
        self.setup_route("production_qwen_ref_4_api.json", [f"ref_{i}" for i in range(1,5)])
        ports = self.graph["4"]["inputs"]
        ports["images.image_1"], ports["images.image_2"] = ports["images.image_2"], ports["images.image_1"]
        self.assertEqual(self.prepare()[0]["status"], "blocked")
        ports["images.image_1"], ports["images.image_2"] = ports["images.image_2"], ports["images.image_1"]
        del self.binds["prompt"]
        self.assertEqual(self.prepare()[0]["status"], "blocked")

    def repair(self):
        mask = Image.new("L",(16,12))
        mask.paste(255,(2,2,8,8)); mask.save(self.root / "mask.png")
        self.settings.update(reference_slots=[], repair={"source":"front.png","mask":"mask.png"})
        self.setup_route("production_qwen_masked_repair_api.json", ["source","mask"])

    def test_repair_preserves_shot_metadata_and_demands_true_composite(self):
        self.repair()
        plan, prepared = self.prepare()
        self.assertEqual(plan["status"], "ready", plan)
        fields = prepared[1]["11"]["inputs"]
        self.assertEqual((fields["destination"], fields["mask"], fields["source"]), (["9",0],["10",0],["7",0]))
        for key, bad in (("destination",["7",0]), ("source",["9",0]), ("resize_source",False), ("x",1)):
            with self.subTest(key=key):
                before = copy.deepcopy(self.graph)
                self.graph["11"]["inputs"][key] = bad
                self.assertEqual(self.prepare()[0]["status"], "blocked")
                self.graph = before

    def test_candidate_validator_guards_real_black_area_and_dimensions(self):
        from ai_studio.core.production.qwen_visual import verify_repair_pixels
        self.repair()
        source, mask = self.root / "front.png", self.root / "mask.png"
        with Image.open(source) as original:
            im = original.copy()
        def data(im):
            buf = io.BytesIO(); im.save(buf, format="PNG"); return buf.getvalue()
        im.putpixel((4,4),(0,0,0))
        verify_repair_pixels(data(im),source,mask)
        im.putpixel((0,0),(255,0,0))
        with self.assertRaisesRegex(ValueError,"outside"):
            verify_repair_pixels(data(im),source,mask)
        with self.assertRaisesRegex(ValueError,"dimensions"):
            verify_repair_pixels(data(im.resize((8,8))),source,mask)


    def test_transparent_or_rotated_repair_inputs_fail_before_gpu(self):
        self.repair()
        source, mask = self.root / "front.png", self.root / "mask.png"
        Image.new("RGBA", (16,12), (200,20,20,0)).save(source)
        self.assertEqual(self.prepare()[0]["status"], "blocked")
        Image.new("RGB",(16,12),"red").save(source)
        exif = Image.Exif(); exif[274] = 6
        with Image.open(mask) as im:
            im = im.copy()
        im.save(mask, exif=exif)
        self.assertEqual(self.prepare()[0]["status"], "blocked")

    def test_dispatch_rejects_outside_drift_not_just_wiring(self):
        from unittest.mock import MagicMock, patch
        self.repair()
        plan, _ = self.prepare()
        client = MagicMock()
        client.upload_image.side_effect = lambda p: p.name
        client.submit.return_value = "qwen-fixture"
        client.wait.return_value = {"outputs":{"8":{"images":[{"filename":"test.png","type":"output"}]}}}
        client.read_output.return_value = (self.root / "side.png").read_bytes()  # all pixels changed
        assets = plan_assets(self.project, self.shot, self.root)
        with patch.object(routing, "_live_checks"):  # only the remote capability table is mocked here
            result = routing.execute_route(self.project,self.shot,self.root,assets,client=client,
                                           expected_route_id=plan["route_id"])
        self.assertEqual(result["status"], "failed", result)
        self.assertIn("outside", str(result))
        self.assertFalse(list(self.root.rglob("candidate.png")))

    def _assert_wrong_qwen_family_blocks(self):
        original = copy.deepcopy(self.graph)
        for node, field, wrong, diagnostic in (
            ("1", "unet_name", "flux1-dev.safetensors", "base"),
            ("2", "type", "flux", "encoder"),
            ("2", "clip_name", "clip_l.safetensors", "encoder"),
            ("3", "vae_name", "sdxl_vae.safetensors", "VAE"),
            ("6", "negative", ["4", 0], "sampler"),
        ):
            with self.subTest(node=node, field=field):
                self.graph = copy.deepcopy(original)
                self.graph[node]["inputs"][field] = wrong
                plan, _ = self.prepare()
                self.assertEqual(plan["status"], "blocked", plan)
                self.assertIn(diagnostic, str(plan["blocked_reasons"]))
        self.graph = copy.deepcopy(original)
        # The encoder still uses the correct VAE while decode uses a separate loader.
        # Both are reachable, so graph reachability alone cannot catch this.
        self.graph["99"] = copy.deepcopy(self.graph["3"])
        self.graph["99"]["inputs"]["vae_name"] = "sdxl_vae.safetensors"
        self.graph["7"]["inputs"]["vae"] = ["99", 0]
        plan, _ = self.prepare()
        self.assertEqual(plan["status"], "blocked", plan)
        self.assertIn("VAE", str(plan["blocked_reasons"]))

    def test_explicit_multiref_proves_actual_qwen_model_path(self):
        self.setup_route("production_qwen_ref_4_api.json", [f"ref_{i}" for i in range(1,5)])
        self._assert_wrong_qwen_family_blocks()

    def test_masked_composite_proves_actual_qwen_model_path(self):
        self.repair()
        self._assert_wrong_qwen_family_blocks()

    def test_legacy_single_reference_stays_unchanged(self):
        del self.settings["reference_slots"]
        del self.shot["scene_id"]
        self.setup_route("production_qwen_ref_api.json", ["ref_1"])
        self.graph["1"]["inputs"]["unet_name"] = "legacy_custom.safetensors"
        self.assertEqual(self.prepare()[0]["status"], "ready")
