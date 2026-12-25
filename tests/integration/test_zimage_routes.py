"""Exercise the registered Z-Image default, Fun controls and native repair."""
import hashlib
import json
import tempfile
import unittest
from pathlib import Path

from PIL import Image

from ai_studio.core.production.assets import plan_assets
from ai_studio.core.production.routing import plan_route
from ai_studio.core.production.control_compat import is_z_image_repair


ROOT = Path(__file__).resolve().parents[2]


class ZImageRoutes(unittest.TestCase):
    def test_registered_default_and_explicit_control_routes(self):
        project = json.loads((ROOT / "examples/production-zimage/project.json").read_bytes())
        project["production"].update(width=384, height=640)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "workflows").mkdir()
            (root / "controls").mkdir()
            for wf in project["production"]["workflows"].values():
                filename = Path(wf["path"]).name
                data = (ROOT / "workflows/image" / filename).read_bytes().replace(b"\r\n", b"\n")
                self.assertEqual(hashlib.sha256(data).hexdigest(), wf["sha256"])
                (root / wf["path"]).write_bytes(data)
            for kind in ("pose", "depth", "canny"):
                Image.new("RGB", (384, 640), "white").save(root / "controls" / (kind+".png"))
            for shot in project["shots"]:
                route = plan_route(project, shot, root, plan_assets(project, shot, root))
                self.assertEqual(route["status"], "ready", route)
                if shot["shot_id"] == 5:
                    self.assertEqual(route["workflow_id"], "krea-art")
                else:
                    self.assertTrue(route["workflow_id"].startswith("zimage-"))
            shot = next(s for s in project["shots"] if s["shot_id"] == 4)
            self.assertEqual(plan_route(project, shot, root, plan_assets(project, shot, root))["workflow_id"], "zimage-still")
            project["negative_prompt"] = "blur"
            rejected = plan_route(project, shot, root, plan_assets(project, shot, root))
            self.assertEqual(rejected["status"], "blocked")
            self.assertIn("CFG 1", rejected["blocked_reasons"][0])
            project.pop("negative_prompt")
            source, mask = root/"source.png", root/"mask.png"
            Image.new("RGB", (384, 640), "gray").save(source)
            edit = Image.new("L", (384, 640), 0)
            edit.paste(255, (80, 80, 144, 144))
            edit.save(mask)
            shot = {"shot_id": 6, "duration": 4, "keyframe_t2i_prompt": "Repair the small mark",
                    "production": {"workflow": "zimage-fun-repair", "assets": {
                        "repair": {"source": {"path": "source.png", "approved": True},
                                   "mask": {"path": "mask.png", "approved": True}}}}}
            project["shots"].append(shot)
            route = plan_route(project, shot, root, plan_assets(project, shot, root))
            self.assertEqual(route["status"], "ready", route)
            graph = json.loads((root/"workflows/production_zimage_fun_inpaint_api.json").read_bytes())
            self.assertTrue(is_z_image_repair(graph, {"source": {}, "mask": {}}))
            shot["production"]["workflow"] = "zimage-still"
            route = plan_route(project, shot, root, plan_assets(project, shot, root))
            self.assertEqual(route["status"], "blocked")

    def test_new_asset_examples_use_zimage_root_tasks(self):
        for name in ("asset-flow-animation", "asset-flow-mv"):
            project = json.loads((ROOT / "examples" / name / "project.json").read_bytes())
            wf = project["production"]["workflows"]["asset-still"]
            self.assertEqual(Path(wf["path"]).name, "production_zimage_t2i_api.json")
            self.assertEqual(wf["bindings"]["prompt"], {"node": "4", "input": "text"})
            self.assertEqual(project["production"]["routes"]["default"], "asset-still")
