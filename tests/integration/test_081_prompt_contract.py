"""Verify authored still prompt intent against production's compiled sampling graph."""
import copy
import hashlib
import json
import tempfile
import unittest
from pathlib import Path

from PIL import Image

from ai_studio.core.asset_tasks.dag import plan_asset_dag
from ai_studio.core.asset_tasks.render import plan_asset_render
from ai_studio.core.production import routing
from ai_studio.core.production.assets import plan_assets

ROOT = Path(__file__).resolve().parents[2]
EXAMPLE = ROOT / "examples/production-zimage/project.json"


class StillPromptContractTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        (self.root / "workflows").mkdir()
        self.project = json.loads(EXAMPLE.read_bytes())
        self.project["production"].update(width=384, height=640)
        self.shot = {"shot_id": 1, "duration": 2, "keyframe_t2i_prompt": "A rainy city",
                     "production": {}}
        self.project["shots"] = [self.shot]

    def prepare(self, name):
        self.shot["production"]["workflow"] = name
        return routing._prepare(self.project, self.shot, self.root,
                                plan_assets(self.project, self.shot, self.root), None)

    def install(self, name):
        desc = self.project["production"]["workflows"][name]
        source = ROOT / "workflows/image" / Path(desc["path"]).name
        data = source.read_bytes().replace(b"\r\n", b"\n")
        self.assertEqual(hashlib.sha256(data).hexdigest(), desc["sha256"])
        (self.root / desc["path"]).write_bytes(data)
        return desc, json.loads(data)

    def compiled(self, name):
        plan, compiled = self.prepare(name)
        self.assertEqual(plan["status"], "ready", plan)
        return plan, compiled[1]

    def test_locked_style_changes_actual_positive_prompt_and_route_id_for_all_three(self):
        for model, field in (("zimage-still", "text"), ("krea-art", "text"),
                             ("qwen-still-research", "prompt")):
            with self.subTest(model=model):
                self.install(model)
                self.project["style_suffix"] = "charcoal grain"
                first, graph1 = self.compiled(model)
                self.project["style_suffix"] = "cel shading"
                second, graph2 = self.compiled(model)
                self.assertEqual(graph1["6"]["inputs"]["positive"], ["4", 0])
                self.assertEqual(graph1["4"]["inputs"][field], "A rainy city\ncharcoal grain")
                self.assertEqual(graph2["4"]["inputs"][field], "A rainy city\ncel shading")
                self.assertNotEqual(first["route_id"], second["route_id"])

    def test_explicit_shot_prompt_overrides_body_but_retains_style_and_camera(self):
        model = "zimage-still"
        self.install(model)
        self.project["style_suffix"] = "cel shading"
        self.shot["production"].update(prompt="A bicycle", camera={"shot_size": "wide"})
        plan, graph = self.compiled(model)
        actual = graph["4"]["inputs"]["text"]
        self.assertTrue(actual.startswith("A bicycle\ncel shading\n"), actual)
        self.assertIn("wide", actual.lower())
        self.assertNotIn("A rainy city", actual)
        self.assertEqual(plan["director_camera"]["approved_prompt"], actual)

    def test_blank_style_keeps_identical_compiled_graph_and_route_id(self):
        model = "zimage-still"
        self.install(model)
        prior, graph = self.compiled(model)
        for style in (None, "", " \n "):
            with self.subTest(style=style):
                self.project["style_suffix"] = style
                blank, actual = self.compiled(model)
                self.assertEqual(graph, actual)
                self.assertEqual(prior["route_id"], blank["route_id"])

    def test_style_preserves_frozen_reference_roles_and_continuity_direction(self):
        model = "qwen-ref-1-research"
        _, template = self.install(model)
        path = self.root / "coat.png"
        Image.new("RGB", (64, 96), "red").save(path)
        ref = {"path": path.name, "approved": True, "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
               "outfit": "red", "view": "full"}
        self.project.update(style_suffix="hand-drawn charcoal", visual_assets={"characters": {"hero": {"references": [ref]}}})
        group = {"reference_slots": [{"role": "wardrobe", "asset_id": "hero", "outfit": "red"}],
                 "props": {"cup": "left hand"}}
        self.project["production"]["continuity"] = {"groups": {"shop": group}}
        self.shot["cast"] = ["hero"]
        self.shot["production"].update(continuity={"group": "shop"}, camera={"shot_size": "wide"})
        plan, graph = self.compiled(model)
        actual = graph["4"]["inputs"]["prompt"]
        self.assertIn("clothing and accessories only", actual)
        self.assertIn("Shot: A rainy city\nhand-drawn charcoal", actual)
        self.assertIn("cup: left hand", actual)
        self.assertIn("wide", actual.lower())
        self.assertEqual(plan["continuity"]["approved_prompt"], actual)
        self.assertEqual(graph["4"]["inputs"]["images"], {"image_1": ["9", 0]})
        self.assertEqual(graph["4"]["inputs"]["negative_prompt"], template["4"]["inputs"]["negative_prompt"])

    def test_unset_qwen_negative_retains_template_then_shot_overrides_project(self):
        model = "qwen-still-research"
        _, template = self.install(model)
        baseline, graph = self.compiled(model)
        self.assertEqual(graph["4"]["inputs"]["negative_prompt"],
                         template["4"]["inputs"]["negative_prompt"])
        self.project["negative_prompt"] = "grain"
        first, graph1 = self.compiled(model)
        self.shot["negative_prompt"] = "soft lighting"
        _, shot_graph = self.compiled(model)
        self.assertEqual(shot_graph["4"]["inputs"]["negative_prompt"], "soft lighting")
        self.shot["production"]["negative_prompt"] = "extra eyes"
        second, graph2 = self.compiled(model)
        self.assertEqual(graph1["4"]["inputs"]["negative_prompt"], "grain")
        self.assertEqual(graph2["4"]["inputs"]["negative_prompt"], "extra eyes")
        self.assertEqual(graph2["6"]["inputs"]["positive"], ["4", 0])
        self.assertEqual(graph2["6"]["inputs"]["negative"], ["4", 1])
        self.assertNotEqual(baseline["route_id"], first["route_id"])
        self.assertNotEqual(first["route_id"], second["route_id"])
        self.shot["production"]["negative_prompt"] = ""
        _, cleared = self.compiled(model)
        self.assertEqual(cleared["4"]["inputs"]["negative_prompt"], "")

    def test_explicit_qwen_negative_without_binding_fails_instead_of_ignoring(self):
        model = "qwen-still-research"
        desc, _ = self.install(model)
        desc["bindings"].pop("negative_prompt", None)
        self.project["negative_prompt"] = "grain"
        plan, _ = self.prepare(model)
        self.assertEqual(plan["status"], "blocked", plan)
        self.assertIn("negative_prompt", plan["blocked_reasons"][0])

    def test_qwen_negative_must_feed_independent_cfg_enabled_sampler(self):
        model = "qwen-still-research"
        self.project["negative_prompt"] = "grain"
        desc, original = self.install(model)
        for field, value in (("negative", ["4", 0]), ("positive", ["4", 1]), ("cfg", 1)):
            with self.subTest(field=field):
                graph = copy.deepcopy(original)
                graph["6"]["inputs"][field] = value
                data = json.dumps(graph).encode()
                desc["sha256"] = hashlib.sha256(data).hexdigest()
                (self.root / desc["path"]).write_bytes(data)
                plan, _ = self.prepare(model)
                self.assertEqual(plan["status"], "blocked", plan)
                self.assertIn("negative", plan["blocked_reasons"][0])

    def test_turbo_shot_can_clear_global_negative_but_cannot_use_nonempty_negative(self):
        for model in ("zimage-still", "krea-art"):
            with self.subTest(model=model):
                self.install(model)
                self.project["negative_prompt"] = "grain"
                self.shot["production"].pop("negative_prompt", None)
                plan, _ = self.prepare(model)
                self.assertEqual(plan["status"], "blocked", plan)
                self.assertIn("CFG 1", plan["blocked_reasons"][0])
                self.shot["production"]["negative_prompt"] = ""
                self.compiled(model)

    def test_pruna_six_step_routes_and_reference_order(self):
        from ai_studio.core.production.image_contract import expected_canvas
        self.project["style_suffix"] = "soft rim lighting"
        self.shot["production"].update(seed=412, camera={"shot_size": "wide"})
        library = self.project["visual_assets"] = {"characters": {}}
        self.shot["cast"] = []
        for count in range(4):
            if count:
                hero = f"hero{count}"
                path = self.root / f"{hero}.png"
                Image.new("RGB", (64, 96), (count, 0, 0)).save(path)
                library["characters"][hero] = {"references": [{"path": path.name, "approved": True,
                    "sha256": hashlib.sha256(path.read_bytes()).hexdigest()}]}
                self.shot["cast"].append(hero)
            stem = f"qwen-ref-{count}" if count else "qwen-still"
            name = stem + "-6step-research"
            desc, _ = self.install(name)
            plan, graph = self.compiled(name)
            self.assertEqual(expected_canvas(graph, desc["output"], desc["bindings"], {}), (384, 640))
            sampler = graph["6"]["inputs"]
            self.assertEqual((sampler["noise_seed"], sampler["cfg"], sampler["model"]), (412, 1., ["12", 0]))
            self.assertEqual(graph["13"]["inputs"]["sampler_name"], "euler")
            self.assertEqual(graph["14"]["inputs"]["sigmas"], "1.0, 0.961054, 0.918949, 0.769302, 0.545554, 0.222292, 0")
            self.assertEqual(graph["12"]["inputs"]["strength_model"], 1.)
            encoder = graph["4"]["inputs"]
            self.assertEqual(encoder["negative_prompt"], "")
            self.assertIn("soft rim lighting", encoder["prompt"])
            self.assertEqual(encoder["images"], {f"image_{i}": [str(8+i), 0] for i in range(1,count+1)})
            self.install(stem + "-research")
            original, baseline = self.compiled(stem + "-research")
            self.assertEqual(baseline["6"]["inputs"]["steps"], 40)
            self.assertNotEqual(plan["route_id"], original["route_id"])

    def test_pruna_requires_installed_adapter_in_server_options(self):
        _, graph = self.install("qwen-still-6step-research")
        loader = graph["12"]
        caps = {"UNETLoader": {"output":["MODEL"]}, "LoraLoaderModelOnly": {"input":{"required":{
            "model":["MODEL"], "strength_model":["FLOAT"], "lora_name":["COMBO", {"options":[]}]}}}}
        with self.assertRaisesRegex(ValueError, "not installed"):
            routing._live_checks(caps, {"12":loader, "1":{"class_type":"UNETLoader", "inputs":{}}})
        caps["UNETLoader"]["input"] = {}
        caps["LoraLoaderModelOnly"]["input"]["required"]["lora_name"][1]["options"].append(
            "p_q_image_2.1_6_steps_v0.2_comfyui_bf16.safetensors")
        routing._live_checks(caps, {"12":loader, "1":{"class_type":"UNETLoader", "inputs":{}}})

    def test_pruna_rejects_negative_and_modified_schedule_even_when_repinned(self):
        name = "qwen-still-6step-research"
        desc, graph = self.install(name)
        self.shot["negative_prompt"] = "blur"
        self.assertIn("CFG 1", str(self.prepare(name)[0]["blocked_reasons"]))
        del self.shot["negative_prompt"]
        graph["14"]["inputs"]["sigmas"] = "1,0"
        raw = json.dumps(graph).encode()
        (self.root / desc["path"]).write_bytes(raw)
        desc["sha256"] = hashlib.sha256(raw).hexdigest()
        self.assertIn("original six-step", str(self.prepare(name)[0]["blocked_reasons"]))

    def test_asset_task_prompt_does_not_inherit_project_still_style(self):
        project = json.loads((ROOT / "examples/asset-flow-animation/project.json").read_bytes())
        project["style_suffix"] = "shot-only style guidance"
        project["negative_prompt"] = "shot-only negative guidance"
        for descriptor in project["production"]["workflows"].values():
            filename = Path(descriptor["path"]).name
            data = (ROOT / "workflows/image" / filename).read_bytes().replace(b"\r\n", b"\n")
            self.assertEqual(hashlib.sha256(data).hexdigest(), descriptor["sha256"])
            (self.root / descriptor["path"]).write_bytes(data)
        (self.root / "project.json").write_text(json.dumps(project), encoding="utf-8")
        dag = plan_asset_dag(project)
        root_task = next(t for t in dag["tasks"] if t["workflow"] == "asset-still" and not t["dependencies"])
        result = plan_asset_render(self.root, root_task["task_id"])
        self.assertEqual(result["status"], "ready", result)
        self.assertEqual(result["approved_prompt"], root_task["prompt"])


if __name__ == "__main__":
    unittest.main()
