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
