"""Production plan, bound image prompt, and immutable review; no GPU or real assets."""
import hashlib
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from PIL import Image

from ai_studio.core.production import pipeline, routing, assets


class CameraProductionTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        template = Path(__file__).resolve().parents[2]/"workflows/image/production_qwen_ref_api.json"
        graph = json.loads(template.read_text(encoding="utf-8-sig"))
        del graph["9"], graph["4"]["inputs"]["images.image_1"]
        blob = json.dumps(graph,sort_keys=True).encode()
        (self.root/"wf.json").write_bytes(blob)
        wf = {"version":"1","path":"wf.json","sha256":hashlib.sha256(blob).hexdigest(),
              "bindings":{"prompt":{"node":"4","input":"prompt"}},
              "output":{"node":"8","key":"images","media_type":"image"}}
        self.shot = {"shot_id":1,"duration":1,"keyframe_t2i_prompt":"Look at the watch.","production":{}}
        self.project = {"shots":[self.shot],"production":{"enabled":True,"routes":{"default":"still"},"workflows":{"still":wf}}}

    def plan(self):
        (self.root/"project.json").write_bytes(json.dumps(self.project,sort_keys=True).encode())
        return pipeline.plan_project(self.root)

    def prepared(self):
        a = assets.plan_assets(self.project,self.shot,self.root)
        return routing._prepare(self.project,self.shot,self.root,a,None)

    def test_legacy_plan_and_prompt_are_unchanged(self):
        plan = self.plan()
        self.assertEqual(plan["status"], "ready", plan)
        self.assertNotIn("camera_sequence_review",plan)
        route, (_,g,*_) = self.prepared()
        self.assertNotIn("director_camera",route)
        self.assertEqual(g["4"]["inputs"]["prompt"],"Look at the watch.")
        self.assertEqual(plan["plan_id"], "80f406d5d2a6197382a719e06501e97286622768e108b948d0612381ad91334a")
        self.assertEqual(route["route_id"], "ee5e5cba9c9750f6d392e5c137fbd2447a6d735531f7ed36a0b6881af5dcb85c")

    def test_real_bound_prompt_review_and_digest_change(self):
        before = self.plan()
        self.shot["production"]["camera"]={"shot_size":"close","focus":"watch","movement":"dolly_in"}
        plan = self.plan()
        self.assertEqual(plan["status"],"ready",plan)
        route, (_,graph,*_) = self.prepared()
        prompt = graph["4"]["inputs"]["prompt"]
        self.assertIn("close-up", prompt)
        self.assertNotIn("dolly", prompt)
        self.assertEqual(route["director_camera"]["approved_prompt"],prompt)
        self.assertNotEqual(before["shots"][0]["route"]["route_id"],route["route_id"])
        review = pipeline.review_project(self.root,plan["plan_id"])
        page = (self.root/review["path"]).read_text(encoding="utf-8")
        self.assertIn("close-up",page)
        self.assertIn("camera_sequence_review",plan)
        self.shot["production"]["camera"]["focus"]="ring"
        self.plan()
        with self.assertRaises(pipeline.Blocked):
            pipeline.review_project(self.root,plan["plan_id"],approve=True)

    def test_explicit_hint_needs_prompt_binding_and_bad_metadata_blocks(self):
        self.shot["production"]["camera"]={"angle":"low"}
        self.project["production"]["workflows"]["still"]["bindings"]={}
        plan = self.plan()
        self.assertEqual(plan["status"],"blocked")
        self.assertIn("prompt",str(plan["shots"][0]["blocked_reasons"]))
        self.shot["production"]["camera"]={"roll_deg":300}
        self.assertIn("roll_deg",str(self.plan()["shots"][0]["blocked_reasons"]))

    def test_review_shows_escaped_final_prompt_and_declared_movement(self):
        self.shot["production"]["camera"]={"focus":"<watch>","movement":"dolly_in"}
        plan = self.plan()
        view = pipeline.review_project(self.root,plan["plan_id"])
        page = (self.root/view["path"]).read_text(encoding="utf-8")
        self.assertIn("已绑定的静帧正向提示词",page)
        self.assertIn("&lt;watch&gt;",page)
        self.assertNotIn("<watch>",page)

    def test_false_positive_binding_is_blocked_before_approval(self):
        self.shot["production"]["camera"]={"view":"front"}
        graph = json.loads((self.root/"wf.json").read_bytes())
        graph["6"]["inputs"]["positive"] = ["4",1]
        blob = json.dumps(graph).encode()
        (self.root/"wf.json").write_bytes(blob)
        self.project["production"]["workflows"]["still"]["sha256"] = hashlib.sha256(blob).hexdigest()
        self.assertIn("positive sampling",str(self.plan()["shots"][0]["blocked_reasons"]))

    def test_camera_suffix_never_enters_negative_through_combination(self):
        graph = json.loads((self.root/"wf.json").read_bytes())
        graph["15"] = {"class_type":"ConditioningCombine",
                       "inputs":{"conditioning_1":["4",1],"conditioning_2":["4",0]}}
        graph["6"]["inputs"]["negative"] = ["15",0]
        blob = json.dumps(graph).encode()
        (self.root/"wf.json").write_bytes(blob)
        self.project["production"]["workflows"]["still"]["sha256"] = hashlib.sha256(blob).hexdigest()
        self.assertEqual(self.plan()["status"], "ready")  # Existing non-director plan is untouched.
        self.shot["production"]["camera"] = {"view":"front"}
        plan = self.plan()
        self.assertEqual(plan["status"],"blocked")
        self.assertIn("negative conditioning",str(plan["shots"][0]["blocked_reasons"]))

    def test_director_supports_separate_clip_negative_encoder(self):
        self.shot["production"]["camera"] = {"view":"front"}
        graph = json.loads((self.root/"wf.json").read_bytes())
        graph["15"] = {"class_type":"CLIPTextEncode","inputs":{"clip":["2",0],"text":"bad focus"}}
        graph["6"]["inputs"]["negative"] = ["15",0]
        blob = json.dumps(graph).encode()
        (self.root/"wf.json").write_bytes(blob)
        self.project["production"]["workflows"]["still"]["sha256"] = hashlib.sha256(blob).hexdigest()
        route, (_,g,*_) = self.prepared()
        self.assertEqual(route["status"],"ready",route)
        self.assertIn("frontal view",g["4"]["inputs"]["prompt"])
        self.assertEqual(g["15"]["inputs"]["text"],"bad focus")

    def test_dispatch_contains_reviewed_prompt_and_rejects_stale_route_before_contact(self):
        self.shot["production"]["camera"]={"angle":"low"}
        route=self.plan()["shots"][0]["route"]
        client=Mock()
        client.submit.side_effect=RuntimeError("end of offline capture")
        a=assets.plan_assets(self.project,self.shot,self.root)
        # The captured graph is intercepted before dispatch; no service/GPU or media generation.
        with patch.object(routing,"_live_checks"):
            routing.execute_route(self.project,self.shot,self.root,a,client=client,expected_route_id=route["route_id"])
        actual=client.submit.call_args.args[0]["4"]["inputs"]["prompt"]
        self.assertEqual(actual,route["director_camera"]["approved_prompt"])
        self.shot["production"]["camera"]["angle"]="high"
        client.reset_mock()
        status=routing.execute_route(self.project,self.shot,self.root,a,client=client,expected_route_id=route["route_id"])
        self.assertEqual(status["status"],"blocked")
        client.capabilities.assert_not_called()
        client.submit.assert_not_called()

    def test_video_camera_metadata_never_changes_video_graph(self):
        graph={"1":{"class_type":"LoadImage","inputs":{"image":"start.png"}},
               "2":{"class_type":"CreateVideo","inputs":{"images":["1",0],"fps":24}},
               "3":{"class_type":"SaveVideo","inputs":{"video":["2",0],"filename_prefix":"test"}}}
        blob=json.dumps(graph).encode()
        (self.root/"wf.json").write_bytes(blob)
        Image.new("RGB",(8,8)).save(self.root/"frame.png")
        self.shot["production"]={"assets":{"storyboard_frame":"frame.png"}}
        self.project["production"]["workflows"]["still"].update(sha256=hashlib.sha256(blob).hexdigest(),
            output={"node":"3","key":"videos","media_type":"video"}, bindings={"source":{"node":"1","input":"image"}})
        baseline,(_,before,*_)=self.prepared()
        self.shot["production"]["camera"]={"movement":"arc","angle":"low"}
        route,(_,after,*_)=self.prepared()
        self.assertEqual(before,after)
        self.assertNotEqual(route["route_id"],baseline["route_id"])
        self.assertEqual(route["director_camera"]["mode"],"review_only")
        self.assertIsNone(route["director_camera"]["approved_prompt"])

    def previs_fixture(self):
        from ai_studio.core.director.previs import export_previs
        camera={"position":[0,-5,1],"target":[0,0,1],"focal_length_mm":36}
        scene={"canvas":{"width":160,"height":96},"near":0.2,"far":15,
               "actors":[{"id":"proxy","position":[0,0,0]}]}
        self.shot["production"]={"camera":camera,"previs":scene}
        self.plan()
        manifest=export_previs(self.root,1)
        self.shot["production"]["assets"]={"controls":{"pose":dict(manifest["suggested_controls"]["pose"],approved=True)}}
        template=Path(__file__).resolve().parents[2]/"workflows/image/production_control_qwen_fun_api.json"
        graph=json.loads(template.read_text(encoding="utf-8-sig"))
        graph["5"]["inputs"].update(width=160,height=96)
        blob=json.dumps(graph).encode()
        (self.root/"wf.json").write_bytes(blob)
        wf=self.project["production"]["workflows"]["still"]
        wf["sha256"]=hashlib.sha256(blob).hexdigest()
        wf["bindings"]["pose"]={"node":"9","input":"image"}
        a=assets.plan_assets(self.project,self.shot,self.root)
        self.assertEqual(a["status"],"ready",a)
        self.assertEqual(routing.plan_route(self.project,self.shot,self.root,a)["status"],"ready")
        return manifest,a

    def test_cached_previs_asset_plan_detects_camera_and_approval_changes(self):
        m,a=self.previs_fixture()
        self.shot["production"]["camera"]["focal_length_mm"]=65
        client=Mock()
        result=routing.execute_route(self.project,self.shot,self.root,a,client=client)
        self.assertEqual(result["status"],"blocked")
        self.assertIn("previs",str(result["blocked_reasons"]))
        client.capabilities.assert_not_called()
        client.submit.assert_not_called()
        self.shot["production"]["camera"]["focal_length_mm"]=36
        self.shot["production"]["assets"]["controls"]["pose"]["approved"]=False
        self.assertEqual(routing.plan_route(self.project,self.shot,self.root,a)["status"],"blocked")

    def test_cached_previs_asset_plan_detects_manifest_bytes_changes(self):
        m,a=self.previs_fixture()
        path=self.root/m["manifest_path"]
        path.write_bytes(path.read_bytes()+b" ")
        self.assertEqual(routing.plan_route(self.project,self.shot,self.root,a)["status"],"blocked")

    def test_sequence_warning_is_visible_and_does_not_block(self):
        a={"position":[0,-2,2],"target":[0,0,1],"axis_group":"table","dialogue_axis":[[0,0,1],[1,0,1]]}
        self.shot["production"]["camera"]=a
        self.project["shots"].append({**self.shot,"shot_id":2,"production":{"camera":dict(a,position=[0,2,2])}})
        plan=self.plan()
        self.assertEqual(plan["status"],"ready",plan)
        self.assertIn("axis_cross",str(plan["camera_sequence_review"]))
        review=pipeline.review_project(self.root,plan["plan_id"])
        self.assertIn("axis_cross",(self.root/review["path"]).read_text(encoding="utf-8"))
