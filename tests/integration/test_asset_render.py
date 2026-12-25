"""Asset render adapter checks using a synthetic project and stub local service."""
from __future__ import annotations

import hashlib
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from PIL import Image

from ai_studio.core.asset_tasks.dag import plan_asset_dag
from ai_studio.core.asset_tasks.render import plan_asset_render, render_asset
from ai_studio.core.production import routing


class AssetRenderTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.shots = [{"shot_id": 1}]
        self.style = {"kind": "style", "asset_id": "palette", "variant": {"version": "v1"}}
        self.requirement = {"kind": "prop", "asset_id": "cup", "variant": {"view": "front"},
                            "required_by": [1], "prompt": "A blue ceramic cup", "workflow": "still"}
        self.project = {
            "title": "Synthetic reference",
            "shots": self.shots,
            "production": {"enabled": True, "width": 480, "height": 640,
                           "asset_tasks": {"enabled": True, "requirements": [self.requirement]},
                           "workflows": {}},
        }
        self._workflow()
        self.save()
        data = io.BytesIO()
        Image.new("RGB", (64, 80), "#74583c").save(data, format="PNG")
        self.png = data.getvalue()

    def _workflow(self, *, with_dep=False, wrong_prompt=False):
        template = "production_qwen_ref_api.json" if with_dep else "t2i_comic_api.json"
        source = Path(__file__).resolve().parents[2] / "workflows" / "image" / template
        graph = json.loads(source.read_bytes())
        graph["5"]["inputs"].update(width=64, height=80)
        graph["6"]["inputs"].update(steps=4, seed=164)
        data = json.dumps(graph).encode()
        (self.root / "image.json").write_bytes(data)
        bindings = {"prompt": {"node": "4", "input": "negative_prompt" if wrong_prompt else "prompt"},
                    "width": {"node": "5", "input": "width"}, "height": {"node": "5", "input": "height"},
                    "seed": {"node": "6", "input": "seed"}}
        if with_dep:
            bindings["ref_1"] = {"node": "9", "input": "image"}
        self.project["production"]["workflows"]["still"] = {
            "version": "1", "path": "image.json", "sha256": hashlib.sha256(data).hexdigest(),
            "bindings": bindings, "output": {"node": "8", "key": "images", "media_type": "image"},
        }

    def save(self):
        (self.root / "project.json").write_text(json.dumps(self.project), encoding="utf-8")

    def tid(self):
        spec = plan_asset_dag(self.project)
        self.assertEqual(spec["status"], "ready", spec)
        return next(t["task_id"] for t in spec["tasks"] if t["asset_id"] == "cup")

    def deps(self, *, bind=True):
        self.requirement["depends_on"] = [self.style]
        self.project["production"]["asset_tasks"]["requirements"].append(self.style)
        (self.root / "palette.png").write_bytes(self.png)
        self.project["visual_assets"] = {"styles": {"palette": {"references": [{
            "approved": True, "path": "palette.png", "sha256": hashlib.sha256(self.png).hexdigest(), "version": "v1",
        }]}}}
        self._workflow(with_dep=bind)
        self.save()

    def client(self):
        api = Mock()
        api.capabilities.return_value = {}
        api.upload_image.return_value = "frozen.png"
        api.submit.return_value = "mock-prompt-id"
        api.wait.return_value = {"outputs": {"8": {"images": [{"type": "output", "subfolder": "",
                                                                "filename": "asset.png"}]}}}
        def completed(_):
            entry = api.wait.return_value["outputs"]["8"]["images"][0]
            entry["filename"] = api.submit.call_args.args[0]["8"]["inputs"]["filename_prefix"] + "_00001_.png"
            return api.wait.return_value
        api.wait.side_effect = completed
        api.read_output.return_value = self.png
        preflight = patch.object(routing, "_live_checks")
        preflight.start()
        self.addCleanup(preflight.stop)
        return api

    def test_plan_read_only_stable_unrelated_project_change(self):
        tid = self.tid()
        before = plan_asset_render(self.root, tid)
        self.assertEqual(before["status"], "ready", before)
        self.assertEqual(before["canvas"], {"width": 64, "height": 80})
        self.assertEqual(before["approved_prompt"], self.requirement["prompt"])
        self.assertFalse((self.root / "output").exists())
        self.project.update(title="Other title")
        self.project["production"].update(width=1024, height=2048)
        self.save()
        self.assertEqual(plan_asset_render(self.root, tid)["render_plan_id"], before["render_plan_id"])

    def test_changed_prompt_refuses_old_plan_before_queue(self):
        tid = self.tid()
        before = plan_asset_render(self.root, tid)
        self.assertEqual(before["status"], "ready", before)
        self.requirement["prompt"] += " with a handle"
        self.save()
        api = self.client()
        rec = render_asset(self.root, tid, before["render_plan_id"], client=api)
        self.assertEqual(rec["status"], "blocked", rec)
        api.capabilities.assert_not_called()
        self.assertFalse((self.root / "output").exists())

    def test_wrong_positive_binding_and_unconsumed_dependency_block(self):
        self._workflow(wrong_prompt=True)
        self.save()
        self.assertEqual(plan_asset_render(self.root, self.tid())["status"], "blocked")
        self.deps(bind=False)
        self.assertEqual(plan_asset_render(self.root, self.tid())["status"], "blocked")

    def test_asset_dependency_is_explicit_reference_and_pinned(self):
        self.deps()
        tid = self.tid()
        plan = plan_asset_render(self.root, tid)
        self.assertEqual(plan["status"], "ready", plan)
        self.assertIn("style for palette", plan["approved_prompt"])
        self.assertEqual(list(plan["dependency_pins"].values())[0]["path"], "palette.png")
        Image.new("RGB", (64, 80), "#080808").save(self.root / "palette.png")
        self.assertEqual(plan_asset_render(self.root, tid)["status"], "blocked")

    def test_approval_revoked_during_capability_or_upload_blocks_submit(self):
        self.deps()
        tid = self.tid()
        plan = plan_asset_render(self.root, tid)
        self.assertEqual(plan["status"], "ready", plan)
        approval = self.project["visual_assets"]["styles"]["palette"]["references"][0]

        def revoke(value):
            approval["approved"] = False
            self.save()
            return value

        api = self.client()
        api.capabilities.side_effect = lambda: revoke({})
        render_asset(self.root, tid, plan["render_plan_id"], client=api)
        api.upload_image.assert_not_called()
        api.submit.assert_not_called()
        approval["approved"] = True
        self.save()
        api = self.client()
        api.upload_image.side_effect = lambda path: revoke("frozen.png")
        render_asset(self.root, tid, plan["render_plan_id"], client=api)
        api.upload_image.assert_called_once()
        api.submit.assert_not_called()

    def test_success_uses_asset_namespace_and_frozen_dependency_bytes(self):
        self.deps()
        tid = self.tid()
        plan = plan_asset_render(self.root, tid)
        self.assertEqual(plan["status"], "ready", plan)
        api = self.client()
        uploaded = []
        api.upload_image.side_effect = lambda path: uploaded.append(path.read_bytes()) or "frozen.png"
        receipt = render_asset(self.root, tid, plan["render_plan_id"], client=api)
        self.assertEqual(receipt["status"], "candidate", receipt)
        self.assertEqual(uploaded, [self.png])
        self.assertEqual(api.submit.call_args.args[0]["9"]["inputs"]["image"], "frozen.png")
        self.assertFalse((self.root / "output" / "production").exists())
        self.assertTrue((self.root / receipt["candidate"]["path"]).is_file())
        self.assertIn(f"output/asset_tasks/{tid}/{plan['fingerprint']}/", receipt["candidate"]["path"])
        self.assertEqual(receipt["candidate"]["sha256"], hashlib.sha256(self.png).hexdigest())


    def test_revocation_during_wait_does_not_publish_a_candidate(self):
        self.deps()
        tid = self.tid()
        plan = plan_asset_render(self.root, tid)
        self.assertEqual(plan["status"], "ready", plan)
        approval = self.project["visual_assets"]["styles"]["palette"]["references"][0]
        api = self.client()
        original = api.wait.return_value

        def revoke(job):
            approval["approved"] = False
            self.save()
            return original

        api.wait.side_effect = revoke
        receipt = render_asset(self.root, tid, plan["render_plan_id"], client=api)
        self.assertEqual(receipt["status"], "submitted", receipt)
        self.assertNotIn("candidate", receipt)
        api.submit.assert_called_once()
        api.read_output.assert_not_called()
        self.assertFalse(list((self.root / "output").rglob("candidate.*")))

    def test_budget_is_frozen_and_a_completed_plan_is_reused(self):
        tid = self.tid()
        prior = plan_asset_render(self.root, tid)
        self.project["production"]["asset_tasks"]["max_attempts"] = 1
        self.save()
        plan = plan_asset_render(self.root, tid)
        self.assertEqual(plan["status"], "ready", plan)
        self.assertEqual(plan["max_attempts"], 1)
        self.assertNotEqual(prior["render_plan_id"], plan["render_plan_id"])
        api = self.client()
        rec = render_asset(self.root, tid, plan["render_plan_id"], client=api)
        self.assertEqual(rec["status"], "candidate", rec)
        second = render_asset(self.root, tid, plan["render_plan_id"], client=api)
        self.assertEqual(second, rec)
        api.submit.assert_called_once()
