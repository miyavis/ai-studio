import json
import tempfile
import unittest
from pathlib import Path

from PIL import Image

from ai_studio.core.production.assets import plan_assets
from ai_studio.core.production import routing


class ControlRouteIntegration080(unittest.TestCase):
    def test_three_approved_maps_route_and_canvas_guard(self):
        repo = Path(__file__).resolve().parents[2]
        template = repo / "workflows/image/production_control_qwen_fun_api.json"
        project = json.loads((repo / "examples/production-control/project.json").read_text(encoding="utf-8"))
        project["production"].update(width=384,height=384)
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp)
            (root/"workflows").mkdir(); (root/"controls").mkdir()
            (root/"workflows"/template.name).write_bytes(template.read_bytes())
            for kind,shot in zip(("pose","depth","canny"),project["shots"]):
                with self.subTest(kind=kind):
                    path=root/"controls"/(kind+".png")
                    Image.new("RGB",(384,384),"white").save(path)
                    ap=plan_assets(project,shot,root)
                    plan, compiled=routing._prepare(project,shot,root,ap,None)
                    self.assertEqual(plan["status"],"ready",plan)
                    graph=compiled[1]
                    self.assertEqual(graph["11"]["inputs"]["image"],["9",0])
                    self.assertEqual(graph["6"]["inputs"]["model"],["11",0])
                    Image.new("RGB",(320,384),"white").save(path)
                    ap=plan_assets(project,shot,root)
                    blocked,_=routing._prepare(project,shot,root,ap,None)
                    self.assertEqual(blocked["status"],"blocked",blocked)

    def test_control_knobs_are_bound_to_fun_and_range_checked(self):
        repo=Path(__file__).resolve().parents[2]
        template=repo/"workflows/image/production_control_qwen_fun_api.json"
        project=json.loads((repo/"examples/production-control/project.json").read_text(encoding="utf-8"))
        project["production"].update(width=384,height=384)
        shot=project["shots"][0]
        workflow=project["production"]["workflows"]["qwen-fun-pose"]
        for label,port in (("control_strength","strength"),("control_start_percent","start_percent"),("control_end_percent","end_percent")):
            workflow["bindings"][label]={"node":"11","input":port}
        shot["production"].update(control_strength=0.65,control_end_percent=0.85)
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp)
            (root/"workflows").mkdir();(root/"controls").mkdir()
            (root/"workflows"/template.name).write_bytes(template.read_bytes())
            Image.new("RGB",(384,384),"white").save(root/"controls/pose.png")
            assets=plan_assets(project,shot,root)
            plan,compiled=routing._prepare(project,shot,root,assets,None)
            self.assertEqual(plan["status"],"ready",plan)
            self.assertEqual((compiled[1]["11"]["inputs"]["strength"],compiled[1]["11"]["inputs"]["end_percent"]),(0.65,0.85))
            shot["production"]["control_start_percent"]=0.9
            blocked,_=routing._prepare(project,shot,root,assets,None)
            self.assertEqual(blocked["status"],"blocked",blocked)
            shot["production"]["control_start_percent"]=0.0
            workflow["bindings"]["control_strength"]={"node":"6","input":"cfg"}
            blocked,_=routing._prepare(project,shot,root,assets,None)
            self.assertEqual(blocked["status"],"blocked",blocked)
