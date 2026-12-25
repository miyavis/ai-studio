"""Repair planning is read-only and authenticated against the approved attempt."""
import contextlib
import hashlib
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from PIL import Image
from ai_studio.cli import production
from ai_studio.core.production import pipeline


class RepairCommandTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        graph = {"1": {"class_type": "LoadImage", "inputs": {"image": "x.png"}},
                 "2": {"class_type": "SaveImage", "inputs": {"images": ["1", 0], "filename_prefix": "x"}}}
        data = json.dumps(graph).encode()
        (self.root / "wf.json").write_bytes(data)
        Image.new("RGB", (128, 128), "#756043").save(self.root / "ref.png")
        self.project = {"production": {"enabled": True, "routes": {"default": "copy"}, "workflows": {"copy": {"version": "1", "path": "wf.json", "sha256": hashlib.sha256(data).hexdigest(),
            "bindings": {"ref_1": {"node": "1", "input": "image"}}, "output": {"node": "2", "key": "images", "media_type": "image"}}}},
            "visual_assets": {"scenes": {"room": {"references": [{"approved": True, "path": "ref.png"}]}}},
            "shots": [{"shot_id": 1, "scene_id": "room", "duration": 2}]}
        self.save()
        self.pid = pipeline.plan_project(self.root)["plan_id"]
        pipeline.review_project(self.root, self.pid)
        pipeline.review_project(self.root, self.pid, approve=True)
        client = Mock()
        client.capabilities.return_value = {"LoadImage": {"input": {"required": {"image": [["input.png"]]}}, "output": ["IMAGE", "MASK"]},
            "SaveImage": {"input": {"required": {"images": ["IMAGE"], "filename_prefix": ["STRING"]}}, "output": [], "output_node": True}}
        client.upload_image.return_value = "local-input.png"
        client.submit.return_value = "fake"
        from tests.integration.test_production_integration import history_for_graph
        client.wait.side_effect = lambda job: history_for_graph(job,client.submit.call_args.args[0],"2")
        client.read_output.return_value = (self.root / "ref.png").read_bytes()
        self.receipt = pipeline.render_shot(self.root, 1, self.pid, client=client)
        self.assertEqual(self.receipt["status"], "rendered", self.receipt)

    def save(self):
        (self.root / "project.json").write_text(json.dumps(self.project), encoding="utf-8")

    def invoke(self, *, aid=None):
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            rc = production.main([str(self.root), "repair-plan", "1", aid or self.receipt["attempt_id"], "hand"])
        return rc, json.loads(output.getvalue())

    def test_valid_candidate_passed_to_advisory_only(self):
        before = sorted(str(p) for p in self.root.rglob("*"))
        with patch("ai_studio.core.production.repair.plan_shot_repair", return_value={"status": "ready", "advisory_only": True}) as planner:
            rc, out = self.invoke()
        self.assertEqual(rc, 0, out)
        planner.assert_called_once()
        self.assertEqual(planner.call_args.args[4]["attempt_id"], self.receipt["attempt_id"])
        self.assertEqual(before, sorted(str(p) for p in self.root.rglob("*")))

    def test_candidate_tamper_and_stale_attempt_rejected(self):
        path = self.root / self.receipt["artifact"]["path"]
        original = path.read_bytes()
        path.write_bytes(b"tampered")
        with patch("ai_studio.core.production.repair.plan_shot_repair") as planner:
            self.assertNotEqual(self.invoke()[0], 0)
            planner.assert_not_called()
        path.write_bytes(original)
        self.project["title"] = "new intent"
        self.save()
        with patch("ai_studio.core.production.repair.plan_shot_repair") as planner:
            self.assertNotEqual(self.invoke()[0], 0)
            planner.assert_not_called()

    def test_missing_approval_refuses_repair_planning(self):
        (self.root / "output" / "production" / "reviews" / self.pid / "approval.json").unlink()
        with patch("ai_studio.core.production.repair.plan_shot_repair") as planner:
            self.assertNotEqual(self.invoke()[0], 0)
            planner.assert_not_called()

    def test_generic_schema_rejects_unknown_continuity_group(self):
        from ai_studio.core.project.schema import validate_project
        shot = self.project['shots'][0]
        shot['h3_motion_prompt'] = 'The subject stands still.'
        shot['production'] = {'continuity': {'group': 'not-registered'}}
        with self.assertRaisesRegex(ValueError, 'continuity|group'):
            validate_project(self.project, camera_template='off', prompt_lint='off')
