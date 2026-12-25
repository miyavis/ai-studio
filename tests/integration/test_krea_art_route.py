"""Krea 2 Turbo is an explicit, asset-free, hash-pinned art route."""
import copy
import hashlib
import json
import tempfile
import unittest
from pathlib import Path

from PIL import Image

from ai_studio.core.asset_tasks.dag import plan_asset_dag
from ai_studio.core.asset_tasks.render import plan_asset_render
from ai_studio.core.production.assets import plan_assets
from ai_studio.core.production.routing import plan_route

ROOT = Path(__file__).resolve().parents[2]


class KreaArtRoute(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        (self.root / "workflows").mkdir()
        self.project = json.loads((ROOT / "examples/production-zimage/project.json").read_bytes())
        self.project["production"].update(width=384, height=640)
        self.wf = self.project["production"]["workflows"]["krea-art"]
        self.graph = json.loads((ROOT/"workflows/image"/Path(self.wf["path"]).name).read_bytes())
        self.data = (ROOT/"workflows/image"/Path(self.wf["path"]).name).read_bytes().replace(b"\r\n", b"\n")
        self.assertEqual(hashlib.sha256(self.data).hexdigest(), self.wf["sha256"])
        (self.root/self.wf["path"]).write_bytes(self.data)
        self.shot = {"shot_id": 99, "duration": 4, "keyframe_t2i_prompt": "A painterly rainy city",
                     "production": {"workflow": "krea-art", "camera": {"shot_size": "wide"}}}
        self.project["shots"] = [self.shot]

    def plan(self):
        return plan_route(self.project, self.shot, self.root, plan_assets(self.project,self.shot,self.root))

    def write(self, graph):
        data = json.dumps(graph).encode()
        (self.root/self.wf["path"]).write_bytes(data)
        self.wf["sha256"] = hashlib.sha256(data).hexdigest()

    def test_art_ready_and_primary_unchanged(self):
        route = self.plan()
        self.assertEqual(route["status"], "ready", route)
        self.assertEqual(route["workflow_id"], "krea-art")
        self.assertEqual(self.project["production"]["routes"]["default"], "zimage-still")
        self.assertIn("wide",route["director_camera"]["approved_prompt"].lower())

    def test_wrong_model_family_sampler_or_batch_blocks(self):
        for node,field,value in (("2","type","qwen_image"),("2","clip_name","qwen_3_4b.safetensors"),
                                  ("3","vae_name","ae.safetensors"),("6","cfg",2),("6","steps",40),
                                  ("6","positive",["12",0]),("12","text","unreviewed"),
                                  ("5","batch_size",2)):
            with self.subTest(node=node,field=field):
                graph=copy.deepcopy(self.graph); graph[node]["inputs"][field]=value
                self.write(graph)
                self.assertEqual(self.plan()["status"], "blocked")

    def test_negative_and_approved_control_block(self):
        self.shot["production"]["negative_prompt"]="blur"
        route=self.plan()
        self.assertEqual(route["status"],"blocked")
        self.assertIn("CFG 1",route["blocked_reasons"][0])
        self.shot["production"].pop("negative_prompt")
        Image.new("RGB",(384,640),"white").save(self.root/"pose.png")
        self.shot["production"]["assets"]={"controls":{"pose":{"path":"pose.png","approved":True}}}
        self.assertEqual(self.plan()["status"],"blocked")

    def test_independent_art_asset_plan(self):
        for mode in ("mv","animation"):
            pr=json.loads((ROOT/"examples"/("asset-flow-"+mode)/"project.json").read_bytes())
            prod=pr["production"]
            self.assertIn("asset-art",prod["workflows"])
            style=next(r for r in prod["asset_tasks"]["requirements"] if r["kind"]=="style")
            style["workflow"]="asset-art"
            for wf in prod["workflows"].values():
                src=ROOT/"workflows/image"/Path(wf["path"]).name
                # Test local exact bytes: repin if the checkout converted line endings.
                data=src.read_bytes(); (self.root/wf["path"]).write_bytes(data)
                wf["sha256"]=hashlib.sha256(data).hexdigest()
            (self.root/"project.json").write_text(json.dumps(pr),encoding="utf8")
            dag=plan_asset_dag(pr)
            self.assertEqual(dag["status"],"ready",dag)
            tid=next(t["task_id"] for t in dag["tasks"] if t["asset_id"]==style["asset_id"])
            result=plan_asset_render(self.root,tid)
            self.assertEqual(result["status"],"ready",result)
            self.assertEqual(result["route"]["workflow_id"],"asset-art")
            self.assertEqual(result["steps"],8)
