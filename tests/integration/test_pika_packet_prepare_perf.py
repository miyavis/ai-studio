"""Native strict Pika avoids one immediate build, not any freshness guard."""
import json
import unittest
from unittest.mock import patch
from tests.integration import test_director_011_delivery as fixtures
from ai_studio.core.production import pipeline
from ai_studio.core.comfy.runner import video_dialogue as packet


class PikaPreparePerf(unittest.TestCase):
    setUp=fixtures.DirectorEndToEnd.setUp
    cli=fixtures.DirectorEndToEnd.cli
    save=fixtures.DirectorEndToEnd.save
    shot=fixtures.DirectorEndToEnd.shot
    init=fixtures.DirectorEndToEnd.init
    plan_and_approve=fixtures.DirectorEndToEnd.plan_and_approve
    fake=fixtures.DirectorEndToEnd.fake
    old_video_fixture=fixtures.DirectorEndToEnd.old_video_fixture
    render_stills_then_advance=fixtures.DirectorEndToEnd.render_stills_then_advance

    def prepare(self):
        self.init("comic",{"title":"pika","h3_backend":"pika_h3_ref2va", "production":{"flow":{"scenes":[{"id":"s","shot_ids":[1]}]}},"shots":[self.shot(1)]})
        self.render_stills_then_advance(); plan=self.plan_and_approve(); pid=plan["plan_id"]
        self.video=self.old_video_fixture(plan["shots"][0]["route"]["render_frames"])
        graph=json.loads(packet._LANDSCAPE.read_bytes())
        self.service=fixtures.FakeComfy(graph,self.png.getvalue(),self.video.read_bytes())
        self.target=self.root/"comfy-input";self.target.mkdir()
        return plan,pid

    def test_native_prepare_first_and_existing_packet_count_and_original_recovery(self):
        plan,pid=self.prepare(); expected=packet.plan_take(self.root,1); ident=expected["plan_id"]
        with (patch("ai_studio.core.comfy.client.input_dir",return_value=self.target),
              patch("ai_studio.core.comfy.client.endpoint",return_value="http://127.0.0.1:8188"),
              patch.object(packet,"_build",wraps=packet._build) as builds):
            caps=self.service.capabilities; counts=[]
            def capabilities():
                counts.append(builds.call_count);return caps()
            with patch.object(self.service,"capabilities",side_effect=capabilities):
                first=pipeline.render_shot(self.root,1,pid,client=self.service)
                self.assertEqual(first["status"],"rendered",first)
                self.assertEqual(counts,[3])
                self.assertEqual(len(self.service.jobs),1)
                self.assertEqual(packet.plan_take(self.root,1),expected)
                self.assertEqual(pipeline.render_shot(self.root,1,pid,client=self.service)["attempt_id"],first["attempt_id"])
                self.assertEqual(len(self.service.jobs),1)
                builds.reset_mock();counts.clear()
                original_wait=self.service.wait
                with patch.object(self.service,"wait",side_effect=TimeoutError("accepted original job")):
                    pending=pipeline.render_shot(self.root,1,pid,new_take=True,client=self.service)
                self.assertEqual(pending["status"],"submitted",pending)
                self.assertEqual(counts,[2])
                self.assertEqual(len(self.service.jobs),2)
                from ai_studio.core.production.shot_recovery import recover_shot
                self.service.lookup=original_wait
                complete=recover_shot(self.root,1,pending["attempt_id"],pid,client=self.service)
                self.assertEqual(complete["status"],"rendered",complete)
                self.assertEqual(len(self.service.jobs),2)
        manifest=json.loads((self.root/f"output/dialogue_takes/001/{ident}/manifest.json").read_bytes())
        self.assertEqual(manifest,{**expected,"bundle":f"output/dialogue_takes/001/{ident}"})
        self.assertEqual(self.service.jobs[0]["12"],self.service.jobs[1]["12"])

    def test_original_approval_revoked_after_first_build_blocks_before_post(self):
        plan,pid=self.prepare(); approval=self.root/"output/production/reviews"/pid/"approval.json"; real=packet._build; first=True
        def build(*args,**kwargs):
            nonlocal first
            result=real(*args,**kwargs)
            if first:
                first=False;approval.unlink()
            return result
        with patch.object(packet,"_build",side_effect=build):
            result=pipeline.render_shot(self.root,1,pid,client=self.service)
        self.assertNotEqual(result["status"],"rendered")
        self.assertEqual(len(self.service.jobs),0)
