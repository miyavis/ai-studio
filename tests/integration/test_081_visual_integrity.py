"""Offline regressions for returned candidate bytes, not just declared metadata."""
from __future__ import annotations

import hashlib
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from PIL import Image

from ai_studio.core.production import pipeline, routing
from ai_studio.core.production.assets import plan_assets

ROOT = Path(__file__).resolve().parents[2]


def encoded(image, fmt="PNG"):
    buf = io.BytesIO()
    image.save(buf, format=fmt)
    return buf.getvalue()


class VisualIntegrity(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.project = json.loads((ROOT / "examples/production-zimage/project.json").read_bytes())
        self.shot = self.project["shots"][3]
        self.sid = self.shot["shot_id"]
        self.project["shots"] = [self.shot]
        self.prod = self.project["production"]
        self.prod.update(width=384, height=640)
        self.wf = self.prod["workflows"]["zimage-still"]
        template = ROOT / "workflows/image" / Path(self.wf["path"]).name
        self.wf["path"] = "approved.json"
        self.set_graph(json.loads(template.read_bytes()))
        self.api = Mock()
        self.api.capabilities.return_value = {}
        self.api.upload_image.side_effect = lambda path: path.name
        self.api.submit.return_value = "offline-job"
        self.api.wait.return_value = {"outputs": {"8": {"images": [{
            "type": "output", "subfolder": "", "filename": "test.png"}]}}}
        live_checks = patch.object(routing, "_live_checks")
        live_checks.start()
        self.addCleanup(live_checks.stop)

    def set_graph(self, graph):
        self.graph = graph
        data = json.dumps(graph).encode()
        (self.root / "approved.json").write_bytes(data)
        self.wf["sha256"] = hashlib.sha256(data).hexdigest()
        (self.root / "project.json").write_text(json.dumps(self.project), encoding="utf-8")

    def approve(self):
        pid = pipeline.plan_project(self.root)["plan_id"]
        pipeline.review_project(self.root, pid)
        pipeline.review_project(self.root, pid, approve=True)
        return pid

    def run_route(self, image, fmt="PNG"):
        self.api.read_output.return_value = encoded(image, fmt)
        assets = plan_assets(self.project, self.shot, self.root)
        return routing.execute_route(self.project, self.shot, self.root, assets, client=self.api)

    def test_service_returns_wrong_size_before_publication(self):
        result = self.run_route(Image.new("RGB", (32, 32), "orange"))
        actual = self.api.submit.call_args.args[0]["5"]["inputs"]
        self.assertEqual((384, 640), (actual["width"], actual["height"]))
        self.assertEqual(result["status"], "failed", result)
        self.assertIn("384", str(result["blocked_reasons"]))
        self.assertFalse(any(self.root.rglob("candidate.*")))

    def test_legacy_wrong_size_receipt_fails_qc_and_cannot_finish_even_with_resize(self):
        pid = self.approve()
        self.api.read_output.return_value = encoded(Image.new("RGB", (384,640), "orange"))
        from tests.integration.test_production_integration import history_for_graph
        self.api.wait.side_effect=lambda job:history_for_graph(job,self.api.submit.call_args.args[0],"8")
        attempt = pipeline.render_shot(self.root, self.sid, pid, client=self.api)
        self.assertEqual(attempt["status"], "rendered", attempt)
        # Rebuild a consistent old receipt like 0.8.0 would seal, with genuine bytes/SHA.
        path = self.root / attempt["artifact"]["path"]
        path.write_bytes(encoded(Image.new("RGB", (32,32), "orange")))
        attempt["artifact"]["sha256"] = hashlib.sha256(path.read_bytes()).hexdigest()
        result_file = next(self.root.rglob("result.json"))
        result_file.write_bytes(pipeline._bytes({"receipt": attempt, "sha256": pipeline._sha(pipeline._bytes(attempt))}))
        result = pipeline.inspect_project(self.root, self.sid, aid=attempt["attempt_id"])
        self.assertEqual(result["results"][0]["metrics"]["objective_status"], "failed", result)
        with self.assertRaises(pipeline.Blocked):
            pipeline.finish_candidate(self.root, self.sid, attempt["attempt_id"], "delivery/bad.png",
                                      width=384, height=640, accept_review=True)
        self.assertFalse((self.root / "delivery/bad.png").exists())

    def test_checked_candidate_still_allows_intentional_delivery_resize(self):
        pid = self.approve()
        self.api.read_output.return_value = encoded(Image.new("RGB", (384,640), "orange"))
        from tests.integration.test_production_integration import history_for_graph
        self.api.wait.side_effect=lambda job:history_for_graph(job,self.api.submit.call_args.args[0],"8")
        attempt = pipeline.render_shot(self.root, self.sid, pid, client=self.api)
        done = pipeline.finish_candidate(self.root, self.sid, attempt["attempt_id"], "delivery/preview.png",
                                         width=48, height=80, accept_review=True)
        self.assertEqual(done["status"], "finished")
        with Image.open(self.root / "delivery/preview.png") as image:
            self.assertEqual((48,80), image.size)

    def test_explicit_delivery_qc_target_does_not_replace_sampling_canvas(self):
        self.prod["qc"] = {"width": 48, "height": 80}
        self.set_graph(self.graph)
        pid = self.approve()
        self.api.read_output.return_value = encoded(Image.new("RGB", (384,640), "orange"))
        from tests.integration.test_production_integration import history_for_graph
        self.api.wait.side_effect=lambda job:history_for_graph(job,self.api.submit.call_args.args[0],"8")
        attempt = pipeline.render_shot(self.root, self.sid, pid, client=self.api)
        done = pipeline.finish_candidate(self.root, self.sid, attempt["attempt_id"], "delivery/preview.png",
                                         width=48, height=80, accept_review=True)
        self.assertEqual(done["delivery_objective_status"], "pass")

    def test_actual_task_canvas_not_project_geometry_governs_asset_receipt(self):
        from tests.integration.test_asset_render import AssetRenderTest
        from ai_studio.core.asset_tasks.render import plan_asset_render, render_asset
        fixture = AssetRenderTest()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        tid = fixture.tid()
        plan = plan_asset_render(fixture.root, tid)
        self.assertEqual(plan["canvas"], {"width":64,"height":80})
        client = fixture.client()
        client.read_output.return_value = encoded(Image.new("RGB", (32,32), "orange"))
        rec = render_asset(fixture.root, tid, plan["render_plan_id"], client=client)
        client.submit.assert_called_once()
        # The already paid job is recoverable, but its invalid output isn't a candidate.
        self.assertEqual(rec["status"], "submitted", rec)
        self.assertIn("32×32", str(rec))
        self.assertFalse(any(fixture.root.rglob("candidate.*")))
        repeated = render_asset(fixture.root, tid, plan["render_plan_id"], client=client)
        self.assertEqual(repeated["status"], "blocked", repeated)
        client.submit.assert_called_once()

    def custom_repair(self):
        source = Image.new("RGB", (32,48), "red")
        source.save(self.root / "source.png")
        mask = Image.new("L", source.size, 0)
        mask.paste(255, (4,4,12,12))
        mask.save(self.root / "mask.png")
        self.shot["production"] = {"assets":{"repair":{"source":"source.png","mask":"mask.png"}}}
        self.wf["bindings"] = {k: {"node": n, "input": "image"} for k,n in (("source","1"),("mask","2"))}
        self.set_graph({
            "1": {"class_type":"LoadImage","inputs":{"image":"source.png"}},
            "2": {"class_type":"LoadImageMask","inputs":{"image":"mask.png","channel":"red"}},
            "3": {"class_type":"ImageCompositeMasked","inputs":{
                "destination":["1",0],"source":["1",0],"mask":["2",0],"resize_source":False,"x":0,"y":0}},
            "4": {"class_type":"ImageInvert","inputs":{"image":["3",0]}},
            "8": {"class_type":"SaveImage","inputs":{"images":["4",0],"filename_prefix":"repair"}}
        })
        return source

    def test_direct_route_rejects_mismatched_decoded_repair_mask_without_gpu(self):
        source = self.custom_repair()
        assets = plan_assets(self.project, self.shot, self.root)
        path = self.root / "mask.png"
        with Image.open(path) as original:
            original.crop((0, 0, 16, 48)).save(path)
        old = assets["mask"]
        # Supply an otherwise genuine approved record; direct routing callers can
        # produce individually checked records without plan_assets' pair check.
        old.update(width=16, height=48, sha256=hashlib.sha256(path.read_bytes()).hexdigest())
        plan = routing.plan_route(self.project, self.shot, self.root, assets)
        self.assertEqual(plan["status"], "blocked", plan)
        self.assertIn("dimensions", str(plan["blocked_reasons"]))
        self.api.read_output.return_value = encoded(source)
        result = routing.execute_route(self.project, self.shot, self.root, assets, client=self.api)
        self.assertEqual(result["status"], "blocked", result)
        self.api.capabilities.assert_not_called()
        self.api.upload_image.assert_not_called()
        self.api.submit.assert_not_called()
        self.assertFalse(any(self.root.rglob("candidate.*")))

    def test_custom_masked_output_guards_identity_format_and_geometry(self):
        source = self.custom_repair()
        for bad, fmt, fname in ((Image.new("RGB",source.size,"cyan"),"PNG","bad.png"),
                                (source,"JPEG","bad.jpg"), (source.resize((16,24)),"PNG","small.png")):
            with self.subTest(fmt=fmt, size=bad.size):
                self.api.wait.return_value["outputs"]["8"]["images"][0]["filename"] = fname
                result = self.run_route(bad,fmt)
                self.assertEqual(result["status"],"failed",result)
        self.assertFalse(any(self.root.rglob("candidate.*")))
        self.api.wait.return_value["outputs"]["8"]["images"][0]["filename"] = "good.png"
        source.paste("blue",(4,4,12,12))
        self.assertEqual(self.run_route(source)["status"],"rendered")
