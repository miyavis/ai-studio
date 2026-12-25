import contextlib
import copy
import hashlib
import io
import json
import tempfile
import unittest
from pathlib import Path
from ai_studio.cli.production import main
from ai_studio.core.production import pipeline, routing

ROOT=Path(__file__).resolve().parents[2]


class ForecastPlanTests(unittest.TestCase):
    def test_qwen_research_paired_plan_and_no_formal_dispatch(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);(root/"workflows").mkdir()
            project=json.loads((ROOT/"examples/production-zimage/project.json").read_bytes())
            wid="qwen-still-research"
            project["production"].update(width=384,height=640)
            project["shots"]=[{"shot_id":1,"duration":2,"keyframe_t2i_prompt":"An empty street",
                               "production":{"workflow":wid}}]
            desc=project["production"]["workflows"][wid]
            (root/desc["path"]).write_bytes((ROOT/"workflows/image"/Path(desc["path"]).name).read_bytes())
            config=root/"project.json";config.write_text(json.dumps(project))
            before=config.read_bytes();out=io.StringIO()
            with contextlib.redirect_stdout(out):
                self.assertEqual(main([str(root),"forecast-benchmark","1"]),0)
            result=json.loads(out.getvalue())
            self.assertFalse(result["formal_submission"])
            base,fast=result["graphs"]["baseline"],result["graphs"]["forecast"]
            self.assertEqual(base["6"]["inputs"]["seed"],fast["6"]["inputs"]["seed"])
            self.assertEqual(base["4"]["inputs"],fast["4"]["inputs"])
            self.assertNotIn("images",base["4"]["inputs"])
            changed=copy.deepcopy(fast)
            added=[k for k in changed if k not in base]
            self.assertEqual(len(added),1)
            self.assertEqual(changed[added[0]]["class_type"],"ForecastCache")
            self.assertEqual(changed["6"]["inputs"]["model"],[added[0],0])
            self.assertEqual(before,config.read_bytes())
            self.assertFalse((root/"output").exists())
            graph_bytes=json.dumps(fast).encode();(root/desc["path"]).write_bytes(graph_bytes)
            desc["sha256"]=hashlib.sha256(graph_bytes).hexdigest();config.write_text(json.dumps(project))
            self.assertEqual(pipeline.plan_project(root)["status"],"blocked")
