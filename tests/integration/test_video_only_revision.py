"""Video-only revisions cannot reopen a still selection or reuse a prior approval."""
import json
import unittest
from tests.integration import test_director_011_delivery as fixtures
from ai_studio.core.production import pipeline, director_phase
from ai_studio.core.comfy.runner import video_dialogue as packet


class VideoOnlyRevision(unittest.TestCase):
    setUp=fixtures.DirectorEndToEnd.setUp
    cli=fixtures.DirectorEndToEnd.cli
    save=fixtures.DirectorEndToEnd.save
    shot=fixtures.DirectorEndToEnd.shot
    init=fixtures.DirectorEndToEnd.init
    fake=fixtures.DirectorEndToEnd.fake
    plan_and_approve=fixtures.DirectorEndToEnd.plan_and_approve
    render_stills_then_advance=fixtures.DirectorEndToEnd.render_stills_then_advance

    def prepare(self):
        self.init("comic",{"title":"Pika revision","h3_backend":"pika_h3_ref2va",
            "production":{"flow":{"scenes":[{"id":"a","shot_ids":[1,2]}]}},"shots":[self.shot(1), self.shot(2)]})
        self.render_stills_then_advance()
        old=self.plan_and_approve()
        return old,json.loads(self.path.read_bytes())

    def test_revision_preserves_frames_and_requires_new_plan_approval(self):
        old,doc=self.prepare(); before=packet._build(self.root,1)
        doc["shots"][0]["h3_motion_prompt"]="Changed base shot"
        self.save(doc); self.cli("plan",success=False)
        doc["shots"][0]["h3_motion_prompt"]=self.shot(1)["h3_motion_prompt"]
        direct=doc["production"]["director"]
        direct["video_overrides"]={"1":{"motion":"Hold on the empty courtyard. A leaf moves slowly.","seed":1936}}
        self.save(doc)
        new=self.cli("plan"); self.assertEqual(new["status"],"ready")
        self.assertNotEqual(new["plan_id"],old["plan_id"])
        self.assertEqual(new["director_storyboard"],old["director_storyboard"])
        self.assertEqual(new["shots"][1],old["shots"][1])
        self.assertEqual(new["shots"][0]["shot"],old["shots"][0]["shot"])
        self.assertEqual(new["shots"][0]["route"]["director_source"],old["shots"][0]["route"]["director_source"])
        self.assertNotEqual(new["shots"][0]["route"]["route_id"],old["shots"][0]["route"]["route_id"])
        with self.assertRaises((ValueError,RuntimeError,OSError)): packet._build(self.root,1)
        self.plan_and_approve()
        _,after,files=packet._build(self.root,1)
        graph=json.loads(files["graph_api.json"])
        self.assertEqual(graph["12"]["inputs"]["seed"],1936)
        self.assertIn(direct["video_overrides"]["1"]["motion"],graph["12"]["inputs"]["timeline_data"])
        self.assertEqual(after["opening_sha256"],before[1]["opening_sha256"])
        self.assertEqual(after["render_frames"],before[1]["render_frames"])
        director_phase.reopen(self.root,fixtures.bytes_sha(self.path))
        self.assertNotIn("video_overrides",json.loads(self.path.read_bytes())["production"]["director"])

    def test_invalid_video_revision_fields_are_rejected(self):
        _,doc=self.prepare();direct=doc["production"]["director"]
        for overrides in ({"3":{"seed":1}}, {"01":{"seed":1}}, {"1":{"seed":True}},
                          {"1":{"seed":-1}}, {"1":{"motion":" "}}, {"1":{"seed":2,"height":256}}, {"1":{}}):
            with self.subTest(overrides=overrides):
                direct["video_overrides"]=overrides;self.save(doc);self.cli("plan",success=False)
