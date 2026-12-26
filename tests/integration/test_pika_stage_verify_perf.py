"""The final pre-POST check is read-only and never repairs missing proof."""
import json
import os
from pathlib import Path
import shutil
import unittest
from unittest.mock import patch
from tests.integration import test_pika_packet_prepare_perf as fixture
from ai_studio.core.production import pipeline
from ai_studio.core.comfy.runner import video_dialogue as packet


class PikaStagePerf(unittest.TestCase):
    def fresh(self):
        fx=fixture.PikaPreparePerf("test_native_prepare_first_and_existing_packet_count_and_original_recovery")
        fx.setUp();self.addCleanup(fx.doCleanups);plan,pid=fx.prepare();return fx,plan,pid

    def run_render(self,fx,pid,mutate=None):
        original=packet.stage_take;calls=[]
        def stage(*args,**kwargs):
            result=original(*args,**kwargs);calls.append(result)
            if len(calls)==1 and mutate: mutate(result)
            return result
        with (patch("ai_studio.core.comfy.client.input_dir",return_value=fx.target),
              patch("ai_studio.core.comfy.client.endpoint",return_value="http://127.0.0.1:8188"),
              patch.object(packet,"stage_take",side_effect=stage)):
            result=pipeline.render_shot(fx.root,1,pid,client=fx.service)
        return result,calls

    def test_one_stage_and_original_single_post(self):
        fx,plan,pid=self.fresh(); result,calls=self.run_render(fx,pid)
        self.assertEqual(result["status"],"rendered",result)
        self.assertEqual(len(calls),1);self.assertEqual(len(fx.service.jobs),1)
        self.assertEqual(pipeline.render_shot(fx.root,1,pid,client=fx.service)["attempt_id"],result["attempt_id"])
        self.assertEqual(len(fx.service.jobs),1)

    def test_missing_graph_or_stamp_or_input_is_not_recreated_or_submitted(self):
        for item in ("graph","stamp","input"):
            with self.subTest(item=item):
                fx,plan,pid=self.fresh(); changed=[]
                def mutate(staged):
                    graph=Path(staged["graph"])
                    path=graph if item=="graph" else (graph.with_name(graph.name.replace('.graph_api.json','.json')) if item=="stamp" else next(fx.target.iterdir()))
                    path.unlink(); changed.append(path)
                result,calls=self.run_render(fx,pid,mutate)
                self.assertNotEqual(result["status"],"rendered",result)
                self.assertEqual(len(calls),1);self.assertEqual(len(fx.service.jobs),0);self.assertFalse(changed[0].exists())

    def test_same_content_directory_or_file_replacement_is_rejected(self):
        for item in ("directory","input"):
            with self.subTest(item=item):
                fx,plan,pid=self.fresh()
                def mutate(staged):
                    if item=="directory":
                        renamed=fx.target.with_name("old-input");fx.target.rename(renamed);shutil.copytree(renamed,fx.target)
                    else:
                        p=next(fx.target.iterdir());new=p.with_name("replacement");new.write_bytes(p.read_bytes());p.unlink();new.rename(p)
                result,calls=self.run_render(fx,pid,mutate)
                self.assertNotEqual(result["status"],"rendered",result);self.assertEqual(len(calls),1);self.assertEqual(len(fx.service.jobs),0)

    def test_tampered_graph_stamp_link_or_project_approval_rejects_post(self):
        for item in ("graph","stamp","hardlink","source","approval","project","endpoint"):
            with self.subTest(item=item):
                fx,plan,pid=self.fresh()
                def mutate(staged):
                    graph=Path(staged["graph"])
                    if item=="graph": graph.write_bytes(b"{}")
                    elif item=="stamp": graph.with_name(graph.name.replace('.graph_api.json','.json')).write_bytes(b"{}")
                    elif item=="hardlink":
                        p=next(fx.target.iterdir()); new=fx.root/"duplicate.png";new.write_bytes(p.read_bytes());p.unlink();os.link(new,p)
                    elif item=="source":
                        path=fx.root/plan["shots"][0]["route"]["director_source"]["path"];path.write_bytes(b"tamper")
                    elif item=="approval": (fx.root/"output/production/reviews"/pid/"approval.json").unlink()
                    elif item=="project":
                        project=json.loads(fx.path.read_bytes());project["title"]="mutated";fx.save(project)
                    else:
                        from ai_studio.core.comfy import client
                        client.endpoint.return_value="http://127.0.0.1:9999"
                result,calls=self.run_render(fx,pid,mutate)
                self.assertNotEqual(result["status"],"rendered",result);self.assertEqual(len(calls),1);self.assertEqual(len(fx.service.jobs),0)
