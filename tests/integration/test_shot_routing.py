"""Offline route/dispatch contract. No model, media service, or network required."""
import copy
import hashlib
import io
import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from PIL import Image
from ai_studio.core.production import routing
from tests.link_fixtures import linked_path


def png(color="red", size=(8, 8)):
    buf = io.BytesIO()
    Image.new("RGB", size, color).save(buf, format="PNG")
    return buf.getvalue()


def sha(data):
    return hashlib.sha256(data).hexdigest()


class FakeClient:
    def __init__(self):
        self.uploads, self.graphs = [], []
        self.data = png("blue")
        self.info = {
            "LoadImage": {"output": ["IMAGE","MASK"], "input": {"required": {"image": [["existing.png"]]}}},
            "SaveImage": {"output_node": True, "input": {"required": {"images": ["IMAGE"]},
                                                         "optional": {"filename_prefix": ["STRING"]}}},
        }
        self.history = {"outputs": {"9": {"images": [{"filename": "result.png", "type": "output", "subfolder": ""}]}}}
    def capabilities(self):
        return self.info
    def upload_image(self, path):
        self.uploads.append(Path(path).read_bytes())
        return "uploaded.png"
    def submit(self, graph):
        self.graphs.append(graph)
        return "job-1"
    def wait(self, job):
        return self.history
    def read_output(self, entry):
        return self.data


class ShotRoutingTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.source = self.root / "ref.png"
        self.source.write_bytes(png())
        self.shot = {"shot_id": 2, "duration": 1.25}
        self.graph = {"1": {"class_type": "LoadImage", "inputs": {"image": "dummy.png"}},
                      "9": {"class_type": "SaveImage", "inputs": {"images": ["1", 0], "filename_prefix": "demo"}}}
        self.wf = {"version": "1.0", "path": "graph.json", "bindings": {"source": {"node": "1", "input": "image"}},
                   "output": {"node": "9", "key": "images", "media_type": "image"}}
        self.prod = {"enabled": True, "fps": 24, "routes": {"default": "copy"}, "workflows": {"copy": self.wf}}
        self.project = {"production": self.prod, "shots": [{"shot_id": 1, "duration": 0.5}, self.shot]}
        self.assets = {"schema_version": 1, "shot_id": 2, "status": "ready", "refs": [], "controls": {},
                       "mask": None, "source": {"binding": "source", "path": "ref.png", "sha256": sha(png())},
                       "binding_requirements": ["source"], "blocked_reasons": []}
        self.client = FakeClient()
        self.save_graph()
    def save_graph(self):
        data = json.dumps(self.graph).encode()
        (self.root / "graph.json").write_bytes(data)
        self.wf["sha256"] = sha(data)
    def plan(self, live=False):
        return routing.plan_route(self.project, self.shot, self.root, self.assets,
                                  self.client.info if live else None)
    def run_route(self, expected=None):
        return routing.execute_route(self.project, self.shot, self.root, self.assets,
                                     client=self.client, expected_route_id=expected)
    def test_static_plan_time_and_live_identity(self):
        plan = self.plan()
        self.assertEqual((plan["status"], plan["capability_status"]), ("ready", "unchecked"))
        self.assertEqual(plan["media_type"], "image")
        self.assertEqual((plan["timing"]["start_frame"], plan["timing"]["end_frame"], plan["timing"]["frames"]), (12, 42, 30))
        self.assertEqual(plan["route_id"], self.plan(True)["route_id"])
        self.assertIsNone(plan["estimate"]["cost"])
    def test_classifier_explicit_priority_then_known_metadata(self):
        for updates, expected in [({"is_climax": True}, "climax"), ({"speaker": "hero","narration": "hello"}, "dialogue"),
                                  ({"no_anchor": True}, "establishing"), ({"production": {"shot_type": "action"}}, "action")]:
            with self.subTest(updates=updates):
                self.shot.update(updates)
                self.assertEqual(self.plan()["category"], expected)
                for key in updates: self.shot.pop(key)
        self.prod["kind"] = "mv"
        self.assertEqual(self.plan()["category"], "mv")
    def test_unmapped_explicit_choice_does_not_fallback(self):
        self.shot["production"] = {"workflow": "absent"}
        self.assertEqual(self.plan()["status"], "blocked")
    def test_missing_asset_binding_or_live_capability(self):
        self.assets["binding_requirements"].append("pose")
        self.assertEqual(self.run_route()["status"], "blocked")
        self.assets["binding_requirements"].pop()
        del self.client.info["SaveImage"]
        self.assertEqual(self.run_route()["status"], "blocked")
        self.assertEqual((self.client.uploads, self.client.graphs), ([], []))
    def test_unverified_hash_or_changed_plan_prevents_submission(self):
        approved = self.plan()["route_id"]
        self.wf["version"] = "2"
        self.assertEqual(self.run_route(approved)["status"], "blocked")
        self.source.write_bytes(png("black"))
        self.assertEqual(self.run_route()["status"], "blocked")
        self.assertFalse(self.client.graphs)
    def test_graph_whitelist_and_undeclared_load(self):
        for new in ["ReadAudio", "PartnerProvider", "LoadImage"]:
            with self.subTest(new=new):
                self.graph["8"] = {"class_type": new, "inputs": {"image": "private.png"}}
                self.save_graph()
                self.assertEqual(self.plan()["status"], "blocked")
    def test_disconnected_control_and_invalid_schema_block(self):
        self.graph["8"] = self.graph["1"].copy()
        self.assets["controls"]["pose"] = dict(self.assets["source"], binding="pose")
        self.assets["binding_requirements"].append("pose")
        self.wf["bindings"]["pose"] = {"node": "8", "input": "image"}
        self.save_graph()
        self.assertEqual(self.plan()["status"], "blocked")
        del self.graph["8"], self.wf["bindings"]["pose"], self.assets["controls"]["pose"]
        self.assets["binding_requirements"].remove("pose")
        self.save_graph()
        self.client.info["SaveImage"]["input"]["required"]["missing"] = ["INT"]
        self.assertEqual(self.run_route()["status"], "blocked")
    def test_upload_and_write_immutable_candidates(self):
        r = self.run_route(self.plan()["route_id"])
        self.assertEqual(r["status"], "rendered", r)
        self.assertEqual(self.client.graphs[0]["1"]["inputs"]["image"], "uploaded.png")
        self.assertEqual((self.root / r["path"]).read_bytes(), self.client.data)
        self.assertEqual((r["sha256"], r["job_id"], r["kind"]), (sha(self.client.data), "job-1", "image"))
        self.assertNotEqual(self.run_route()["path"], r["path"])
        self.assertEqual(self.source.read_bytes(), png())
    def test_server_output_untrusted(self):
        for filename, data in [("../private.png", png()), ("bad.png", b"not image")]:
            self.client.history["outputs"]["9"]["images"][0]["filename"] = filename
            self.client.data = data
            self.assertEqual(self.run_route()["status"], "failed")
        self.assertFalse(list(self.root.rglob("candidate.png")))
    def test_unsafe_graph_location_and_output_location(self):
        self.wf["path"] = "../graph.json"
        self.assertEqual(self.plan()["status"], "blocked")
        self.wf["path"] = "graph.json"
        with tempfile.TemporaryDirectory() as external:
            linked_path(self.root / "output", external)
            self.assertEqual(self.run_route()["status"], "blocked")
            self.assertEqual(list(Path(external).iterdir()), [])
            self.assertFalse(self.client.graphs)
    def test_offline_and_disabled_make_no_http_calls(self):
        self.prod["enabled"] = False
        with patch.object(self.client, "capabilities", side_effect=AssertionError):
            self.assertEqual(self.run_route()["status"], "blocked")
    def test_bound_fields_and_declared_result_type(self):
        self.wf["bindings"]["source"]["input"] = "imag"
        self.assertEqual(self.plan()["status"], "blocked")
        self.wf["bindings"]["source"]["input"] = "image"
        self.wf["output"]["media_type"] = "video"
        self.assertEqual(self.plan()["status"], "blocked")


    def test_matches_bundled_qwen_templates(self):
        self.assets.update(source=None, binding_requirements=[])
        self.shot["keyframe_t2i_prompt"] = "A white bird by a lake."
        for kind in ("comic", "mv"):
            path = Path(routing.__file__).parents[4] / "workflows" / "image" / f"t2i_{kind}_api.json"
            data = path.read_bytes()
            (self.root / "graph.json").write_bytes(data)
            self.wf.update(sha256=sha(data), bindings={"prompt": {"node": "4", "input": "prompt"},
                                                       "seed": {"node": "6", "input": "seed"}},
                           output={"node": "8", "key": "images", "media_type": "image"})
            self.assertEqual(self.plan()["status"], "ready", self.plan())
            self.assertIn("TextEncodeQwenImage21", self.plan()["required_nodes"])

    def test_bundled_reference_graph_passes_one_approved_reference_to_encoder(self):
        from ai_studio.core.production.assets import plan_assets
        self.project["visual_assets"] = {"characters": {"hero": {"references": [{"path": "ref.png","approved": True}]}}}
        self.shot.update(cast=["hero"], keyframe_t2i_prompt="Show <image1> standing on a bridge.")
        self.assets = plan_assets(self.project, self.shot, self.root)
        path = Path(routing.__file__).parents[4] / "workflows/image/production_qwen_ref_api.json"
        data = path.read_bytes()
        graph = json.loads(data)
        (self.root / "graph.json").write_bytes(data)
        self.wf.update(sha256=sha(data), bindings={"ref_1": {"node": "9", "input": "image"},
                                                   "prompt": {"node": "4", "input": "prompt"}},
                       output={"node": "8", "key": "images", "media_type": "image"})
        # Fixture is a synthetic subset of /object_info, not hardware validation.
        output_types = {"LoadImage": ["IMAGE", "MASK"], "UNETLoader": ["MODEL"], "CLIPLoader": ["CLIP"],
                        "VAELoader": ["VAE"], "KSampler": ["LATENT"], "EmptyLatentImage": ["LATENT"],
                        "VAEDecode": ["IMAGE"], "TextEncodeQwenImage21": ["CONDITIONING", "CONDITIONING"]}
        info = self.client.info
        for node in graph.values():
            cls = node["class_type"]
            if cls not in info:
                fields = {}
                for field, value in node["inputs"].items():
                    if field == "images" or field.startswith("images."):
                        if cls == "TextEncodeQwenImage21":
                            fields["images"] = ["COMFY_AUTOGROW_V3", {"template": {
                                "names": [f"image_{i}" for i in range(1, 17)], "min": 0,
                                "input": {"required": {"image": ["IMAGE"]}}}}]
                            continue
                    typ = (output_types[graph[value[0]]["class_type"]][value[1]] if isinstance(value, list)
                           else "INT" if type(value) is int else "FLOAT" if type(value) is float
                           else "STRING")
                    fields[field] = [typ]
                info[cls] = {"input":{"required": fields}}
            info[cls]["output"] = output_types.get(cls, [])
        self.client.history["outputs"]["8"] = self.client.history["outputs"].pop("9")
        latent = graph["5"]["inputs"]
        self.client.data = png("blue", (latent["width"], latent["height"]))
        result = self.run_route(self.plan()["route_id"])
        self.assertEqual(result["status"], "rendered", result)
        submitted = self.client.graphs[0]
        self.assertEqual(submitted["4"]["inputs"]["images.image_1"], ["9", 0])
        self.assertNotIn("images", submitted["4"]["inputs"])
        original = info["TextEncodeQwenImage21"]["input"]["required"]["images"]
        for wrong in (["IMAGE"], ["*"], ["COMFY_AUTOGROW_V3"], ["COMFY_AUTOGROW_V3", {"template":{
                "names":["image_2"], "min":0, "input":{"required":{"image":["IMAGE"]}}}}]):
            info["TextEncodeQwenImage21"]["input"]["required"]["images"] = wrong
            self.assertEqual(self.run_route()["status"], "blocked")
        info["TextEncodeQwenImage21"]["input"]["required"]["images"] = original
        self.assertEqual(submitted["9"]["inputs"]["image"], "uploaded.png")
        self.assertEqual(self.client.uploads, [self.source.read_bytes()])
        self.assets["refs"].append(dict(self.assets["refs"][0], binding="ref_2"))
        self.assets["binding_requirements"].append("ref_2")
        self.assertEqual(self.run_route()["status"], "blocked")
        self.assertEqual(len(self.client.graphs), 1)

    def test_timing_matches_storyboard_order_and_only_existing_markers(self):
        self.project["shots"].reverse()
        self.prod["kind"] = "mv"
        self.prod["timeline"] = {"markers": [{"time": 0.0, "label": "opening"},
            {"time": 0.5, "label": "cut"}, {"time": 1.0, "label": "accent"}, {"time": 1.75, "label": "next shot"}]}
        timing = self.plan()["timing"]
        self.assertEqual((timing["start_frame"],timing["end_frame"]), (12, 42))
        self.assertEqual([(x["label"], x["offset_frame"]) for x in timing["markers"]], [("cut",0),("accent",12)])

    def test_incompatible_object_info_malformed_asset_options_fail_closed(self):
        self.client.info["LoadImage"]["output"] = ["MASK"]
        self.assertEqual(self.run_route()["status"], "blocked")
        self.shot["production"] = {"assets": "invalid"}
        self.assertEqual(self.plan()["status"], "blocked")

    @unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "needs local FFmpeg/FFprobe")
    def test_existing_still_as_mock_silent_video_candidate(self):
        video = self.root / "sample.mp4"
        subprocess.run(["ffmpeg", "-v","error", "-nostdin","-loop","1","-i",str(self.source),
                        "-t","0.1","-an","-pix_fmt","yuv420p",str(video)], check=True, timeout=20)
        self.graph["2"] = {"class_type": "CreateVideo", "inputs": {"images": ["1",0], "fps": 24}}
        self.graph["9"] = {"class_type": "SaveVideo", "inputs": {"video": ["2",0], "filename_prefix": "test"}}
        self.save_graph()
        self.wf.update(output={"node": "9", "key": "images", "media_type":"video"})
        self.client.info.update(CreateVideo={"input":{"required":{"images":["IMAGE"],"fps":["FLOAT"]}},"output":["VIDEO"]},
             SaveVideo={"output_node":True,"input":{"required":{"video":["VIDEO"],"filename_prefix":["STRING"]}}})
        self.client.info["LoadImage"]["output"] = ["IMAGE","MASK"]
        self.client.history["outputs"]["9"]["images"][0]["filename"] = "silent.mp4"
        self.client.data = video.read_bytes()
        output = self.run_route(self.plan()["route_id"])
        self.assertEqual(output["status"],"rendered",output)
        self.assertEqual((self.root/output["path"]).read_bytes(), video.read_bytes())

    def test_live_capability_missing_slot_or_lying_status(self):
        self.client.info["LoadImage"].pop("output", None)
        self.assertEqual(self.run_route()["status"], "blocked")
        self.assertFalse(self.client.graphs)
        self.client.info["LoadImage"]["output"] = ["IMAGE", "MASK"]
        self.client.history["status"] = {"status_str":"success", "completed":False}
        self.assertEqual(self.run_route()["status"], "failed")

    def test_control_and_mask_must_feed_control_or_repair_node(self):
        self.graph["1"]["class_type"] = "LoadImageMask"
        self.graph["1"]["inputs"]["channel"] = "red"
        self.graph["2"] = {"class_type":"MaskToImage", "inputs":{"mask":["1",0]}}
        self.graph["9"]["inputs"]["images"] = ["2",0]
        self.save_graph()
        self.assets["mask"] = dict(self.assets.pop("source"), binding="mask")
        self.assets["binding_requirements"] = ["mask"]
        self.wf["bindings"] = {"mask":{"node":"1","input":"image"}}
        self.assertEqual(self.plan()["status"], "blocked")
        self.graph["1"] = {"class_type":"LoadImage", "inputs":{"image":"unused.png"}}
        del self.graph["2"]
        self.graph["9"]["inputs"]["images"] = ["1",0]
        self.save_graph()
        self.assets["controls"]["pose"] = dict(self.assets.pop("mask"), binding="pose")
        self.assets["binding_requirements"] = ["pose"]
        self.wf["bindings"] = {"pose":{"node":"1","input":"image"}}
        self.assertEqual(self.plan()["status"], "blocked")

    def test_control_and_repair_are_wired_to_real_conditioning_and_mask_inputs(self):
        # Input connected to output through a control node and masked edit.
        self.graph.update({
            "2": {"class_type":"LoadImage","inputs":{"image":"pose.png"}},
            "3": {"class_type":"LoadImageMask","inputs":{"image":"mask.png","channel":"red"}},
            "4": {"class_type":"ControlNetApply","inputs":{"image":["2",0]}},
            "5": {"class_type":"KSampler","inputs":{"positive":["4",0]}},
            "6": {"class_type":"VAEDecode","inputs":{"samples":["5",0]}},
            "7": {"class_type":"ImageCompositeMasked","inputs":{"destination":["1",0],"source":["6",0],"mask":["3",0]}}})
        self.graph["9"]["inputs"]["images"] = ["7",0]
        self.save_graph()
        self.wf["bindings"].update(pose={"node":"2","input":"image"}, mask={"node":"3","input":"image"})
        self.assets["controls"]["pose"] = dict(self.assets["source"], binding="pose")
        mask = Image.new("L", (8,8))
        mask.putpixel((0,0),255)
        mask.save(self.root/"mask.png")
        self.assets["mask"] = {"binding":"mask","path":"mask.png","sha256":sha((self.root/"mask.png").read_bytes())}
        self.assets["binding_requirements"].extend(["pose","mask"])
        self.assertEqual(self.plan()["status"], "ready", self.plan())

    def test_uninstalled_model_enum_blocks_without_submitting(self):
        self.graph.update({"5":{"class_type":"VAELoader","inputs":{"vae_name":"new.safetensors"}},
                           "6":{"class_type":"VAEEncode","inputs":{"pixels":["1",0], "vae":["5",0]}},
                           "7":{"class_type":"VAEDecode","inputs":{"samples":["6",0],"vae":["5",0]}}})
        self.graph["9"]["inputs"]["images"] = ["7",0]
        self.save_graph()
        self.client.info.update(
            VAELoader={"input":{"required":{"vae_name":[["installed.safetensors"]]}},"output":["VAE"]},
            VAEEncode={"input":{"required":{"pixels":["IMAGE"],"vae":["VAE"]}},"output":["LATENT"]},
            VAEDecode={"input":{"required":{"samples":["LATENT"],"vae":["VAE"]}},"output":["IMAGE"]})
        self.assertEqual(self.run_route()["status"], "blocked")
        self.assertFalse(self.client.uploads or self.client.graphs)

    def test_local_client_requires_real_output_dir_and_own_generated_filename(self):
        cfg = routing.comfy_client
        # The root sentinel triggers runtime discovery even in an offline test.
        with (patch.object(cfg, "endpoint", return_value="http://127.0.0.1:8188"),
              patch.object(cfg, "runtime_layout") as layout):
            layout.return_value.output_dir = cfg.BASE_DIR.resolve()
            with patch.object(cfg, "COMFY_OUTPUT_DIR", cfg.BASE_DIR), self.assertRaises(ValueError):
                routing.LocalVisualClient()
            with patch.object(cfg, "COMFY_OUTPUT_DIR", self.root):
                client = routing.LocalVisualClient()
                with patch.object(cfg, "queue_prompt", return_value="ok") as queue:
                    graph = copy.deepcopy(self.graph)
                    graph["9"]["inputs"]["filename_prefix"] = "production_" + "0"*32
                    client.submit(graph)
                    queue.assert_called_once()
                with self.assertRaises(ValueError):
                    client.read_output({"type":"output","subfolder":"","filename":self.source.name})

    def test_default_client_does_not_contact_nonlocal_host(self):
        with patch.object(routing.comfy_client, "COMFY_URL", "https://other.invalid"), self.assertRaises(ValueError):
            routing.LocalVisualClient()

    def test_live_unknown_or_wrong_literal_schema_never_reaches_upload(self):
        fields = self.client.info["SaveImage"]["input"]["optional"]
        for schema in (["IMAGE"], ["COMBO"], ["UNKNOWN"], ["*"], ["COMBO",{"options":None}]):
            fields["filename_prefix"] = schema
            self.assertEqual(self.run_route()["status"], "blocked", schema)
        fields["filename_prefix"] = ["STRING"]
        for schema in (["IMAGE"], ["COMBO"], ["UNKNOWN"]):
            self.client.info["LoadImage"]["input"]["required"]["image"] = schema
            self.assertEqual(self.run_route()["status"], "blocked", schema)
        self.assertFalse(self.client.uploads or self.client.graphs)

    def setup_video_route(self):
        """A reviewed source and a different approved reference, no network."""
        other = self.root / "alternate.png"
        other.write_bytes(png("green"))
        self.assets["refs"] = [{"binding":"ref_1", "path":"alternate.png","sha256":sha(other.read_bytes())}]
        self.assets["binding_requirements"].append("ref_1")
        self.graph["2"] = {"class_type":"LoadImage","inputs":{"image":"unbound-ref.png"}}
        self.wf["bindings"]["ref_1"] = {"node":"2","input":"image"}
        self.graph["8"] = {"class_type":"CreateVideo","inputs":{"images":["1",0],"fps":24}}
        self.graph["9"] = {"class_type":"SaveVideo","inputs":{"video":["8",0],"filename_prefix":"preview"}}
        self.wf["output"] = {"node":"9","key":"videos","media_type":"video"}

    def setup_save_video_v3(self):
        self.setup_video_route()
        self.graph["3"] = {"class_type": "ImageBatch", "inputs": {"image1": ["1", 0], "image2": ["2", 0]}}
        self.graph["8"]["inputs"]["images"] = ["3", 0]
        self.wf["output"]["key"] = "images"

        def combo(*options):
            return ["COMFY_DYNAMICCOMBO_V3", {"options": [
                {"key": key, "inputs": groups} for key, groups in options
            ]}]

        encoding = combo(("auto", {"required": {}}),
                         ("re-encode", {"required": {"crf": ["FLOAT", {"min": 0, "max": 51}]}}))
        codec = combo(("auto", {"required": {}}), ("h264", {"optional": {"encoding": encoding}}))
        self.client.info.update(
            ImageBatch={"input": {"required": {"image1": ["IMAGE"], "image2": ["IMAGE"]}}, "output": ["IMAGE"]},
            CreateVideo={"input": {"required": {"images": ["IMAGE"], "fps": ["FLOAT"]}}, "output": ["VIDEO"]},
            SaveVideo={"output_node": True, "input": {
                "required": {"video": ["VIDEO"], "filename_prefix": ["STRING"], "format": combo(
                    ("mp4", {"required": {"codec": codec}}),
                    ("webm", {"required": {"codec": combo(("auto", {"required": {}}))}}),
                )},
                "optional": {"codec": codec},
            }},
        )
        self.graph["9"]["inputs"].update({"format": "mp4", "format.codec": "h264",
                                         "format.codec.encoding": "re-encode", "format.codec.encoding.crf": 18})

    def test_save_video_v3_checks_selected_nested_options_and_keeps_route_id(self):
        self.setup_save_video_v3()
        self.save_graph()
        live = self.plan(True)
        self.assertEqual((live["status"], live["capability_status"]), ("ready", "checked"), live)
        self.assertEqual(live["route_id"], self.plan()["route_id"])

    def test_save_video_v3_blocks_invalid_branch_before_any_upload(self):
        self.setup_save_video_v3()
        fields = self.graph["9"]["inputs"]
        valid = fields.copy()
        cases = (
            ("unsupported format", {"format": "nonexistent"}, None),
            ("codec disallowed by format", {"format": "webm"}, None),
            ("missing codec", {}, "format.codec"),
            ("missing CRF", {}, "format.codec.encoding.crf"),
            ("inapplicable CRF", {"format.codec.encoding": "auto"}, None),
            ("outside CRF range", {"format.codec.encoding.crf": 52}, None),
            ("unknown input", {"format.codec.encoding.unknown": 1}, None),
            ("nested audio input", {"format.codec.audio": ["1", 0]}, None),
            ("duplicate codec spellings", {"codec": "h264"}, None),
        )
        self.save_graph()
        self.assertEqual(self.plan(True)["status"], "ready")
        for case, updates, remove in cases:
            with self.subTest(case=case):
                fields.clear()
                fields.update(valid | updates)
                if remove:
                    del fields[remove]
                self.save_graph()
                self.assertEqual(self.run_route()["status"], "blocked")
                self.assertFalse(self.client.uploads or self.client.graphs)

    def test_save_video_v3_normalizes_legacy_codec_on_dispatch_only(self):
        self.setup_save_video_v3()
        fields = self.graph["9"]["inputs"]
        for key in [key for key in fields if key.startswith("format.")]:
            del fields[key]
        fields["codec"] = "auto"
        self.save_graph()
        approved = self.plan()["route_id"]
        self.assertEqual(self.plan(True)["status"], "ready")
        # Stop exactly at dispatch: this test needs no encoder or mock video bytes.
        submitted = []
        def submit(graph):
            submitted.append(graph)
            raise ValueError("dispatch captured")
        with patch.object(self.client, "submit", side_effect=submit):
            self.run_route(approved)
        self.assertEqual(len(submitted), 1)
        self.assertEqual(submitted[0]["9"]["inputs"]["format.codec"], "auto")
        self.assertNotIn("codec", submitted[0]["9"]["inputs"])
        self.assertEqual(json.loads((self.root / "graph.json").read_bytes())["9"]["inputs"]["codec"], "auto")

    def test_save_video_legacy_schema_keeps_top_level_codec(self):
        self.setup_save_video_v3()
        fields = self.graph["9"]["inputs"]
        for key in [key for key in fields if key.startswith("format.")]:
            del fields[key]
        fields["codec"] = "h264"
        self.client.info["SaveVideo"]["input"] = {"required": {
            "video": ["VIDEO"], "filename_prefix": ["STRING"], "format": [["mp4"]], "codec": [["h264"]]
        }}
        self.save_graph()
        self.assertEqual(self.plan(True)["status"], "ready")

    def test_video_batch_requires_approved_source_in_first_slot(self):
        self.setup_video_route()
        self.graph["3"] = {"class_type":"ImageBatch","inputs":{"image1":["2",0],"image2":["1",0]}}
        self.graph["8"]["inputs"]["images"] = ["3",0]
        self.save_graph()
        plan = self.plan()
        self.assertEqual(plan["status"],"blocked",plan)
        with patch.object(self.client, "capabilities", side_effect=AssertionError("preflight must not run")):
            self.assertEqual(self.run_route()["status"],"blocked")
        self.assertFalse(self.client.uploads or self.client.graphs)
        self.graph["3"]["inputs"] = {"image1":["1",0],"image2":["2",0]}
        self.save_graph()
        self.assertEqual(self.plan()["status"],"ready",self.plan())

    def test_wan_video_requires_actual_first_frame_conditioning_chain(self):
        self.setup_video_route()
        self.graph["3"] = {"class_type":"WanFirstLastFrameToVideo","inputs":{
            "start_image":["2",0], "end_image":["1",0]}}
        self.graph["4"] = {"class_type":"KSampler","inputs":{
            "positive":["3",0], "negative":["3",1], "latent_image":["3",2]}}
        self.graph["5"] = {"class_type":"VAEDecode","inputs":{"samples":["4",0]}}
        self.graph["8"]["inputs"]["images"] = ["5",0]
        self.save_graph()
        self.assertEqual(self.plan()["status"],"blocked")
        self.graph["3"]["inputs"] = {"start_image":["1",0], "end_image":["2",0]}
        self.save_graph()
        self.assertEqual(self.plan()["status"],"ready",self.plan())
        # A real start_image port in a connected node still does not prove
        # the sampler uses the corresponding reference conditioning.
        self.graph["6"] = {"class_type":"TextEncodeQwenImage21","inputs":{"images":{"image_1":["2",0]}}}
        self.graph["4"]["inputs"]["positive"] = ["6",0]
        self.graph["4"]["inputs"]["negative"] = ["6",1]
        self.save_graph()
        self.assertEqual(self.plan()["status"],"blocked")
        del self.graph["6"]
        self.graph["4"]["inputs"].update(positive=["3",0],negative=["3",1])
        self.graph["3"] = {"class_type":"WanImageToVideo","inputs":{
            "start_image":["1",0],"ref_pad_image":["2",0]}}
        self.save_graph()
        self.assertEqual(self.plan()["status"],"ready",self.plan())
        self.graph["3"]["inputs"] = {"start_image":["2",0],"ref_pad_image":["1",0]}
        self.save_graph()
        self.assertEqual(self.plan()["status"],"blocked")
        self.assertFalse(self.client.graphs)

    def test_unknown_video_frame_transform_blocks(self):
        self.setup_video_route()
        self.graph["3"] = {"class_type":"ImageBlend","inputs":{"image1":["1",0],"image2":["2",0]}}
        self.graph["8"]["inputs"]["images"] = ["3",0]
        self.save_graph()
        self.assertEqual(self.plan()["status"],"blocked")
