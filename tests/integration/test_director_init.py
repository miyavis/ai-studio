"""Director bootstrap never treats old media, authoring or approvals as ready."""
import hashlib
import json
from pathlib import Path
import os
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

from ai_studio.core.asset_tasks.ledger import storage
from ai_studio.core.project.director_init import initialize
from ai_studio.core.project.director_workflows import still_registrations


def project():
    return {
        "title": "Test-only invented film",
        "delivery_size": [1376, 768],
        "character_anchor": "fictional courier",
        "character_ref_image": "refs/courier.png",
        "negative_prompt": "blurry",
        "music": {"lyrics": "[Instrumental]", "source_file": "output/song.flac"},
        "quality": {"enabled": True, "storyboard_review": True},
        "shots": [{"shot_id": 1, "duration": 4, "narration": "",
                   "keyframe_t2i_prompt": "A fictional courier in soft light.",
                   "h3_motion_prompt": "The camera holds on the fictional courier."}],
    }


class DirectorInit(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.path = self.root / "project.json"
        self.authored = project()
        self.raw = self.write(self.authored, bom=True)

    def write(self, authored, *, bom=False):
        raw = (b"\xef\xbb\xbf" if bom else b"") + json.dumps(authored, indent=1).encode()
        self.path.write_bytes(raw)
        return raw

    def preview(self, kind="mv"):
        return initialize(self.root, kind)

    def apply(self, kind="mv", preview=None):
        return initialize(self.root, kind, project_revision=(preview or self.preview(kind))["project_revision"])

    def snapshot(self):
        return {item.relative_to(self.root).as_posix():
                (item.read_bytes(), item.stat().st_mtime_ns) if item.is_file() else None
                for item in self.root.rglob("*")}

    def test_preview_and_apply_preserve_project_and_legacy_bytes(self):
        (self.root / "refs").mkdir()
        (self.root / "refs/courier.png").write_bytes(b"private original")
        (self.root / "output").mkdir()
        (self.root / "output/song.flac").write_bytes(b"existing output, not a verified audio file")
        before = self.snapshot()
        preview = self.preview()
        self.assertEqual(before, self.snapshot())
        self.assertEqual("preview", preview["status"])
        self.assertEqual(hashlib.sha256(self.raw).hexdigest(), preview["project_revision"])
        self.assertTrue(preview["required_fields"])
        prod = preview["proposed_production"]
        self.assertEqual("zimage-still", prod["routes"]["default"])
        self.assertEqual((864, 480), (prod["width"], prod["height"]))
        self.assertEqual({"schema_version": 1, "phase": "stills", "video_workflow": "pika-dialogue-take"},
                         prod["director"])
        self.assertEqual({"enabled": True, "mode": "mv", "sections": []}, prod["flow"])
        self.assertEqual({"mode": "music", "markers": [], "phrases": [], "captions": []}, prod["timeline"])
        self.assertNotIn("audio", prod["flow"])
        self.assertEqual([], prod["asset_tasks"]["requirements"])
        result = self.apply(preview=preview)
        self.assertEqual("applied", result["status"])
        final = json.loads(self.path.read_text(encoding="utf-8-sig"))
        self.assertEqual(self.authored, {k:v for k,v in final.items() if k != "production"})
        self.assertEqual(prod, final["production"])
        self.assertTrue(self.path.read_bytes().startswith(b"\xef\xbb\xbf"))
        self.assertEqual((self.root / result["project_backup"]).read_bytes(), self.raw)
        self.assertEqual(result["project_revision"], storage.sha(self.path.read_bytes()))
        for rel in ("refs/courier.png", "output/song.flac"):
            self.assertEqual(before[rel], self.snapshot()[rel])
        for recipe in prod["workflows"].values():
            graph = (self.root / recipe["path"]).read_bytes()
            self.assertEqual(recipe["sha256"], storage.sha(graph))
            graph = json.loads(graph)
            for location in recipe["bindings"].values():
                self.assertIn(location["input"], graph[location["node"]]["inputs"])
            output = recipe["output"]
            self.assertEqual("SaveVideo" if output["media_type"] == "video" else "SaveImage",
                             graph[output["node"]]["class_type"])

        # Fresh exact revision is idempotent: no rewrite, duplicate backup or recopy.
        before = self.snapshot()
        self.assertEqual("unchanged", self.apply()["status"])
        self.assertEqual(before, self.snapshot())

    def test_comic_authored_scene_partition_routes_real_zimage_plan(self):
        authored = {
            "title": "Synthetic corridor",
            "production": {"flow": {"scenes": [{"id": "a", "shot_ids": [1]}]}},
            "shots": [{"shot_id": 1, "duration": 4,
                       "keyframe_t2i_prompt": "A hand-painted empty fictional corridor.",
                       "h3_motion_prompt": "Curtains drift softly in the empty corridor."}],
        }
        self.write(authored)
        preview = self.preview("comic")
        self.assertEqual((480, 864), tuple(preview["proposed_production"][x] for x in ("width", "height")))
        self.assertEqual(authored["production"]["flow"]["scenes"],
                         preview["proposed_production"]["flow"]["scenes"])
        self.apply("comic", preview)
        from ai_studio.core.production.pipeline import plan_project
        plan = plan_project(self.root)
        self.assertEqual("ready", plan["status"], plan["shots"][0]["blocked_reasons"])
        self.assertEqual("stills", plan["director_phase"])
        self.assertEqual("zimage-still", plan["shots"][0]["route"]["workflow_id"])

    def test_real_cli_preview_apply_and_formal_review(self):
        self.write({"title": "Synthetic test-only room",
                    "shots": [{"shot_id": 1, "duration": 4,
                               "keyframe_t2i_prompt": "A fictional quiet empty room.",
                               "h3_motion_prompt": "Window curtains drift gently."}],
                    "production": {"flow": {"scenes": [{"id": "a", "shot_ids": [1]}]}}})
        args = [sys.executable, "-m", "ai_studio.cli.production", str(self.root)]
        def call(*tail):
            result = subprocess.run(args + list(tail), capture_output=True, encoding="utf-8",
                                    env=dict(os.environ, PYTHONIOENCODING="utf-8"),
                                    cwd=Path(__file__).resolve().parents[2], timeout=30)
            self.assertEqual(0, result.returncode, result.stderr or result.stdout[:2048])
            return json.loads(result.stdout)
        before = self.snapshot()
        preview = call("init", "--kind", "comic")
        self.assertEqual(before, self.snapshot())
        applied = call("init", "--kind", "comic", "--project-revision", preview["project_revision"])
        self.assertEqual("applied", applied["status"])
        plan = call("plan")
        self.assertEqual("ready", plan["status"])
        self.assertEqual("zimage-still", plan["shots"][0]["route"]["workflow_id"])
        review = call("review", plan["plan_id"])
        self.assertEqual("review", review["status"])
        self.assertTrue((self.root / review["path"]).is_file())
        self.assertEqual("unchanged", call("init", "--kind", "comic", "--project-revision",
                                           applied["project_revision"])["status"])

    def test_bootstrap_backend_selection_and_conflicts(self):
        from ai_studio.core.comfy import client
        with mock.patch.dict(client.CFG, {"h3_backend": "pika_h3_ref2va"}):
            for kind, authored, route in (
                    ("mv", {}, "pika-dialogue-take"),
                    ("comic", {}, "pika-dialogue-take"),
                    ("mv", {"h3_backend": "pi_h3"}, "h3-director-i2v"),
                    ("comic", {"h3_backend": "pi_h3"}, "h3-director-fl2va"),
                    ("mv", {"mv_frame_mode": "fl2va"}, "h3-director-fl2va")):
                with self.subTest(kind=kind, authored=authored):
                    self.write(dict(project(), **authored))
                    info = self.preview(kind)["proposed_production"]
                    self.assertEqual(route, info["director"]["video_workflow"])
                    self.assertIn("h3-director-fl2va", info["workflows"])
            self.write(dict(project(), mv_frame_mode="fl2va", h3_backend="pika"))
            with self.assertRaises(ValueError):
                self.preview()
            self.write(dict(project(), h3_backend="pi_h3", production={"director": {
                "schema_version": 1, "phase": "stills", "video_workflow": "pika-dialogue-take"}}))
            with self.assertRaisesRegex(ValueError, "冲突"):
                self.preview()

    def test_existing_authored_routes_never_overwritten(self):
        recipe = still_registrations()["krea-art"]
        authored = project()
        authored["production"] = {"enabled": False, "routes": {"default": "my-choice", "mv": "krea-art"},
                                  "workflows": {"my-choice": dict(recipe, version="local"),
                                                "krea-art": recipe}}
        self.write(authored)
        result = self.apply()
        self.assertEqual(authored["production"]["routes"], result["proposed_production"]["routes"])
        self.assertEqual(authored["production"]["workflows"]["my-choice"],
                         result["proposed_production"]["workflows"]["my-choice"])

    def test_stale_revision_never_creates_output(self):
        preview = self.preview()
        self.write(dict(self.authored, title="Changed outside studio"))
        before = self.snapshot()
        with self.assertRaisesRegex(ValueError, "发生变化|已变化"):
            self.apply(preview=preview)
        self.assertEqual(before, self.snapshot())

    def test_conflicting_graph_or_registration_rejected(self):
        (self.root / "workflows").mkdir()
        (self.root / "workflows/production_zimage_t2i_api.json").write_bytes(b"custom, never replace")
        before = self.snapshot()
        with self.assertRaisesRegex(ValueError, "不同"):
            self.preview()
        self.assertEqual(before, self.snapshot())
        authored = dict(self.authored, production={"workflows": {"zimage-still": {"custom": True}}})
        self.write(authored)
        before = self.snapshot()
        with self.assertRaisesRegex(ValueError, "冲突"):
            self.preview()
        self.assertEqual(before, self.snapshot())

    def test_overwriting_editor_during_apply_preserves_their_bytes(self):
        preview = self.preview()
        latest = b'{"title":"concurrent edit"}'
        publish = storage.publish
        calls = []
        def changed_after_first_publish(root, rel, data, **kwargs):
            publish(root, rel, data, **kwargs)
            calls.append(rel)
            if len(calls) == 1:
                self.path.write_bytes(latest)
        with mock.patch.object(storage, "publish", side_effect=changed_after_first_publish):
            with self.assertRaisesRegex(ValueError, "发生变化"):
                self.apply(preview=preview)
        self.assertEqual(latest, self.path.read_bytes())
        self.assertEqual(1, len(calls))

    def test_retry_missing_template_uses_known_pin_without_project_rewrite(self):
        result = self.apply()
        before = self.path.read_bytes(), self.path.stat().st_mtime_ns
        lost = self.root / result["files"][0]["path"]
        digest = storage.sha(lost.read_bytes())
        lost.unlink()  # Only this test's temporary project fixture.
        result = self.apply()
        self.assertEqual("applied", result["status"])
        self.assertEqual(digest, storage.sha(lost.read_bytes()))
        self.assertEqual(before, (self.path.read_bytes(), self.path.stat().st_mtime_ns))

    def test_nested_workflow_project_is_not_modified(self):
        (self.root / "workflows").mkdir()
        (self.root / "workflows/project.json").write_bytes(b'{"other.project":true}')
        before = self.snapshot()
        with self.assertRaisesRegex(ValueError, "嵌套"):
            self.preview()
        self.assertEqual(before, self.snapshot())

    def test_shared_workbench_claim_prevents_writes(self):
        preview = self.preview()
        # Windows denies reads of the locked byte. Create the lock and take
        # snapshots outside the held lock; still exercise the real busy guard.
        with storage.claim(self.root, "output/workbench/jobs", create=True) as locked:
            self.assertTrue(locked)
        before = self.snapshot()
        with storage.claim(self.root, "output/workbench/jobs", create=False) as locked:
            self.assertTrue(locked)
            with self.assertRaisesRegex(ValueError, "已有工作台"):
                self.apply(preview=preview)
        self.assertEqual(before, self.snapshot())

    def test_hardlink_project_rejected(self):
        try:
            os.link(self.path, self.root / "alias.json")
        except OSError as exc:
            self.skipTest(str(exc))
        with self.assertRaisesRegex(ValueError, "硬链接"):
            self.preview()

    def test_pruna_asset_planning_across_project_categories(self):
        from ai_studio.core.asset_tasks.dag import plan_asset_dag
        from ai_studio.core.asset_tasks.render import plan_asset_render
        name = "qwen-still-6step-research"
        for category in ("mv", "short", "comic"):
            with self.subTest(category=category):
                root = self.root / category / "pilot"
                root.mkdir(parents=True)
                kind = "comic" if category == "comic" else "mv"
                path = root / "project.json"
                requirement = {"kind":"prop", "asset_id":"cup", "variant":{"view":"front"},
                               "prompt":"A cup", "workflow":name}
                path.write_text(json.dumps({"title":"Pilot", "shots":[{"shot_id":1,"duration":4}],
                    "production":{"asset_tasks":{"requirements":[requirement]}}}), encoding="utf8")
                initialize(root, kind, project_revision=initialize(root, kind)["project_revision"])
                project = json.loads(path.read_bytes())
                prod = project["production"]
                self.assertEqual(prod["routes"]["default"], "zimage-still")
                self.assertIn("qwen-still-research", prod["workflows"])
                self.assertNotIn("qwen-ref-4-6step-research", prod["workflows"])
                tid = plan_asset_dag(project)["tasks"][0]["task_id"]
                self.assertEqual(plan_asset_render(root, tid)["status"], "blocked")
                prod["director"]["qwen_research_only"] = True
                path.write_text(json.dumps(project), encoding="utf8")
                result = plan_asset_render(root, tid)
                self.assertEqual(result["status"], "ready", result)
                self.assertEqual(result["steps"], 6)

    def test_asset_tasks_require_explicit_qwen_research_before_any_post(self):
        from ai_studio.core.asset_tasks.dag import plan_asset_dag
        from ai_studio.core.asset_tasks.render import plan_asset_render, render_asset

        requirement = {"kind": "prop", "asset_id": "cup", "variant": {"view": "front"},
                       "prompt": "An original blue ceramic cup.", "required_by": [1],
                       "workflow": "qwen-still-research"}
        self.write({"title": "Synthetic", "shots": [{"shot_id": 1, "duration": 4}],
                    "production": {"asset_tasks": {"requirements": [requirement]}}})
        self.apply("comic")
        authored = json.loads(self.path.read_bytes())
        tid = plan_asset_dag(authored)["tasks"][0]["task_id"]
        plan = plan_asset_render(self.root, tid)
        self.assertEqual("blocked", plan["status"])
        self.assertIn("qwen_research_only", " ".join(plan["blocked_reasons"]))

        authored["production"]["director"]["qwen_research_only"] = True
        self.write(authored)
        plan = plan_asset_render(self.root, tid)
        self.assertEqual("ready", plan["status"], plan)
        # Revocation must invalidate even a previously reviewed exact plan; a
        # fake API records zero actual calls when stale rendering is attempted.
        authored["production"]["director"]["qwen_research_only"] = False
        self.write(authored)
        api = mock.Mock()
        rec = render_asset(self.root, tid, plan["render_plan_id"], client=api)
        self.assertEqual("blocked", rec["status"], rec)
        self.assertEqual([], api.mock_calls)

        # Z-Image uses Qwen3VL text encoding in the shipped graph. That is
        # not permission to use Qwen Image 2.1, nor should it block this still.
        for workflow in ("zimage-still", "krea-art"):
            authored["production"]["asset_tasks"]["requirements"][0]["workflow"] = workflow
            self.write(authored)
            self.assertEqual("ready", plan_asset_render(self.root, tid)["status"])

    def test_qwen_model_loader_detection_not_shared_qwen_text_encoder(self):
        from ai_studio.core.asset_tasks.render import _requires_qwen_research
        self.assertTrue(_requires_qwen_research({"a": {"class_type": "UNETLoader",
            "inputs": {"unet_name": r"qwen\qwen_image_2.1_bf16.safetensors"}}}))
        self.assertTrue(_requires_qwen_research({"a": {"class_type": "ModelPatchLoader",
            "inputs": {"name": "qwen_image_2.1_fun_controlnet_union_int8.safetensors"}}}))
        self.assertFalse(_requires_qwen_research({"a": {"class_type": "CLIPLoader",
            "inputs": {"clip_name": "qwen3vl_4b_fp8_scaled.safetensors"}}}))

    def test_invalid_project_never_rewritten(self):
        for raw in (b'{"title":"a","title":"b"}', b'{"bad":NaN}', b'{"bad":1e999}'):
            with self.subTest(raw=raw):
                self.path.write_bytes(raw)
                before = self.snapshot()
                with self.assertRaises(ValueError):
                    self.preview()
                self.assertEqual(before, self.snapshot())


if __name__ == "__main__":
    unittest.main()
