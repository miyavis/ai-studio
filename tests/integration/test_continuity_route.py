"""Opt-in cross-shot continuity: current approved assets and real routing."""
import copy
import hashlib
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from PIL import Image

from ai_studio.core.production.assets import plan_assets
from ai_studio.core.production import routing


class ContinuityRouteTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        def image(name, color):
            p = self.root / name
            Image.new("RGB", (64, 96), color).save(p)
            return {"path": name, "approved": True, "sha256": hashlib.sha256(p.read_bytes()).hexdigest()}
        self.red = dict(image("red.png", "red"), outfit="red", view="full")
        self.blue = dict(image("blue.png", "blue"), outfit="blue", view="full")
        self.depth = image("depth.png", "gray")
        self.group = {"reference_slots": [{"role": "wardrobe", "asset_id": "hero", "outfit": "red"}],
                      "props": {"cup": "left hand"}, "lighting": "warm light from screen left"}
        self.one = {"shot_id": 1, "duration": 1, "cast": ["hero"], "keyframe_t2i_prompt": "Establish the setting.",
                    "production": {"continuity": {"group": "shop", "end_pose": "seated"},
                                   "assets": {"controls": {"depth": self.depth}}}}
        self.two = copy.deepcopy(self.one)
        self.two["shot_id"] = 2
        self.two["production"]["continuity"]["start_pose"] = "seated"
        self.project = {"shots": [self.two, self.one],
                        "visual_assets": {"characters": {"hero": {"references": [self.blue, self.red]}}},
                        "production": {"enabled": True, "width": 64, "height": 96,
                                       "routes": {"default": "still"},
                                       "continuity": {"groups": {"shop": self.group}},
                                       "workflows": {"still": {}}}}
        base = Path(__file__).resolve().parents[2] / "workflows/image/production_control_qwen_fun_api.json"
        self.graph = json.loads(base.read_bytes())
        self.graph["4"]["inputs"]["images"] = {"image_1": ["12", 0]}
        self.graph["12"] = {"class_type": "LoadImage", "inputs": {"image": "ref.png"}}
        self.wf = self.project["production"]["workflows"]["still"]
        self.wf.update(version="1", path="wf.json",
                       output={"node": "8", "key": "images", "media_type": "image"},
                       bindings={"depth": {"node": "9", "input": "image"},
                                 "ref_1": {"node": "12", "input": "image"},
                                 "width": {"node": "5", "input": "width"},
                                 "height": {"node": "5", "input": "height"},
                                 "prompt": {"node": "4", "input": "prompt"}})
        self.save_graph()

    def save_graph(self):
        data = json.dumps(self.graph).encode()
        (self.root / "wf.json").write_bytes(data)
        self.wf["sha256"] = hashlib.sha256(data).hexdigest()

    def assets(self, shot=None):
        return plan_assets(self.project, shot or self.two, self.root)

    def test_both_shots_select_same_approved_wardrobe_and_feed_depth_together(self):
        a, b = self.assets(self.one), self.assets(self.two)
        for result in (a, b):
            self.assertEqual(result["status"], "ready", result)
            self.assertEqual(result["refs"][0]["sha256"], self.red["sha256"])
            self.assertEqual(result["refs"][0]["reference_role"], "wardrobe")
        route, compiled = routing._prepare(self.project, self.two, self.root, b, None)
        self.assertEqual(route["status"], "ready", route)
        inputs = compiled[1]
        self.assertEqual(inputs["6"]["inputs"]["model"], ["11", 0])
        self.assertEqual(inputs["11"]["inputs"]["image"], ["9", 0])
        self.assertEqual(inputs["4"]["inputs"]["images"], {"image_1": ["12", 0]})
        self.assertIn("cup: left hand", inputs["4"]["inputs"]["prompt"])
        self.assertIn("warm light from screen left", inputs["4"]["inputs"]["prompt"])
        self.assertIn("seated", inputs["4"]["inputs"]["prompt"])
        self.assertNotIn("warm light", inputs["4"]["inputs"]["negative_prompt"])
        self.assertEqual(route["continuity"]["reference_status"], "bound")

    def test_final_positive_prompt_uses_wardrobe_reference_for_clothing_only(self):
        route, _ = routing._prepare(self.project, self.two, self.root, self.assets(), None)
        prompt = route["continuity"]["approved_prompt"]
        self.assertIn("clothing and accessories only", prompt)
        self.assertIn("not framing", prompt)

    def test_review_keeps_bound_inputs_distinct_from_authored_change(self):
        from ai_studio.core.director.continuity import review_continuity
        self.two["production"]["continuity"]["change"] = {
            "approved": True, "reason": "Light changes as the door opens", "lighting": "door glow"
        }
        rows = []
        for shot in self.project["shots"]:
            a = self.assets(shot)
            route = routing.plan_route(self.project, shot, self.root, a)
            rows.append(dict(shot=shot, shot_id=shot["shot_id"], assets=a, route=route,
                             status=route["status"], blocked_reasons=route["blocked_reasons"]))
        review = review_continuity(rows)
        self.assertEqual(review["basis"], "authored-and-bound-inputs-not-pixels")
        self.assertEqual([s["shot_id"] for s in review["shots"]], [1, 2])
        self.assertEqual(review["shots"][1]["references"][0]["reference_role"], "wardrobe")
        self.assertTrue(any(f["code"] == "authored_change" and f["shot_id"] == 2 for f in review["findings"]))

    def test_legacy_direct_routes_keep_original_timing_contract(self):
        legacy = copy.deepcopy(self.project)
        detached = copy.deepcopy(self.two)
        del detached["production"]["continuity"]
        legacy["shots"][0] = copy.deepcopy(detached)
        # Detached legacy shot objects may override the current prompt.
        detached["keyframe_t2i_prompt"] = "Updated prompt, no continuity lock."
        a = plan_assets(legacy, detached, self.root)
        route, compiled = routing._prepare(legacy, detached, self.root, a, None)
        self.assertEqual(route["status"], "ready", route)
        self.assertEqual(compiled[1]["4"]["inputs"]["prompt"], detached["keyframe_t2i_prompt"])
        self.assertEqual(route["timing"]["start_frame"], 24)
        absent = copy.deepcopy(legacy)
        del absent["shots"]
        route = routing.plan_route(absent, detached, self.root, a)
        self.assertEqual(route["status"], "ready", route)
        self.assertEqual(route["timing"]["start_frame"], 0)
        for rows in ([], [self.one], [self.one, detached, detached], [{"shot_id": True}], "malformed", [None]):
            with self.subTest(rows=rows):
                legacy["shots"] = rows
                # The original timing check already rejects malformed, missing or duplicate IDs.
                route = routing.plan_route(legacy, detached, self.root, a)
                self.assertEqual(route["status"], "blocked", route)
                self.assertTrue(route["blocked_reasons"])

    def test_detached_old_shot_cannot_bypass_current_continuity_opt_in(self):
        current = self.two
        old = copy.deepcopy(current)
        del old["production"]["continuity"]
        legacy = copy.deepcopy(self.project)
        legacy["shots"][0] = old
        stale_asset_plan = plan_assets(legacy, old, self.root)
        self.assertEqual(routing.plan_route(legacy, old, self.root, stale_asset_plan)["status"], "ready")
        route = routing.plan_route(self.project, old, self.root, stale_asset_plan)
        self.assertEqual(route["status"], "blocked", route)
        self.assertIn("current shot", str(route["blocked_reasons"]))

    def test_shipped_template_paths_and_binding_roles_remain_supported(self):
        for count in (1, 2):
            with self.subTest(count=count):
                base = Path(__file__).resolve().parents[2] / f"workflows/image/production_qwen_fun_ref_{count}_api.json"
                data = base.read_bytes()
                (self.root / "wf.json").write_bytes(data)
                self.wf["sha256"] = hashlib.sha256(data).hexdigest()
                if count == 2:
                    self.group["reference_slots"].insert(0, {"role": "identity", "asset_id": "hero", "outfit": "blue"})
                    self.wf["bindings"]["ref_2"] = {"node": "13", "input": "image"}
                route = routing.plan_route(self.project, self.two, self.root, self.assets())
                self.assertEqual(route["status"], "ready", route)

    def test_unconnected_reference_cannot_count_as_wardrobe_lock(self):
        self.graph["4"]["inputs"]["images"].clear()
        self.save_graph()
        self.assertEqual(routing.plan_route(self.project, self.two, self.root, self.assets())["status"], "blocked")

    def test_pose_mismatch_needs_explained_approval(self):
        c = self.two["production"]["continuity"]
        c["start_pose"] = "standing"
        self.assertIn("pose", str(self.assets()["blocked_reasons"]))
        c["change"] = {"approved": False, "reason": "jump cut", "allow_pose_jump": True}
        self.assertEqual(self.assets()["status"], "blocked")
        c["change"]["approved"] = True
        a = self.assets()
        self.assertEqual(a["status"], "ready", a)
        self.assertEqual(a["continuity"]["change"]["reason"], "jump cut")
        self.assertEqual(a["continuity"]["previous_pose"]["shot_id"], 1)

    def test_missing_pin_and_mutated_or_revoked_inputs_block(self):
        digest = self.red.pop("sha256")
        a = self.assets()
        self.assertEqual(a["status"], "blocked", a)
        self.assertIn("SHA-256", " ".join(a["blocked_reasons"]))
        self.red["sha256"] = digest
        approved = self.assets()
        self.red["approved"] = False
        route = routing.plan_route(self.project, self.two, self.root, approved)
        self.assertEqual(route["status"], "blocked", route)
        self.red["approved"] = True
        Image.new("RGB", (64, 96), "orange").save(self.root / "red.png")
        self.assertEqual(routing.plan_route(self.project, self.two, self.root, approved)["status"], "blocked")

    def test_asset_override_and_depth_removal_cannot_bypass_cached_plan(self):
        approved = self.assets()
        self.two["production"]["assets"]["reference_slots"] = [self.group["reference_slots"][0]]
        self.assertEqual(self.assets()["status"], "blocked")
        self.assertEqual(routing.plan_route(self.project, self.two, self.root, approved)["status"], "blocked")
        self.two["production"]["assets"].pop("reference_slots")
        del self.two["production"]["assets"]["controls"]
        self.assertEqual(routing.plan_route(self.project, self.two, self.root, approved)["status"], "blocked")

    def test_no_ref_binding_blocks_and_actual_upload_uses_locked_hash(self):
        a = self.assets()
        ref = self.wf["bindings"].pop("ref_1")
        route = routing.plan_route(self.project, self.two, self.root, a)
        self.assertEqual(route["status"], "blocked")
        self.assertIn("ref_1", str(route["blocked_reasons"]))
        self.wf["bindings"]["ref_1"] = ref
        route = routing.plan_route(self.project, self.two, self.root, a)
        sent = {}
        client = Mock()
        def upload(p):
            sent[p.name] = hashlib.sha256(p.read_bytes()).hexdigest()
            return p.name
        client.upload_image.side_effect = upload
        client.submit.side_effect = RuntimeError("captured without GPU")
        with patch.object(routing, "_live_checks"):
            got = routing.execute_route(self.project, self.two, self.root, a, client=client,
                                        expected_route_id=route["route_id"])
        self.assertEqual(got["attempts"], 1, got)
        inputs = client.submit.call_args.args[0]
        self.assertEqual(inputs["4"]["inputs"]["images.image_1"], ["12", 0])
        self.assertEqual(sent[inputs["12"]["inputs"]["image"]], self.red["sha256"])
        self.assertEqual(sent[inputs["9"]["inputs"]["image"]], self.depth["sha256"])

    def test_dispatch_revalidates_approval_after_capability_lookup(self):
        a = self.assets()
        route = routing.plan_route(self.project, self.two, self.root, a)
        client = Mock()
        def revoke():
            self.red["approved"] = False
            return {}
        client.capabilities.side_effect = revoke
        with patch.object(routing, "_live_checks"):
            got = routing.execute_route(self.project, self.two, self.root, a, client=client,
                                        expected_route_id=route["route_id"])
        self.assertEqual(got["status"], "blocked", got)
        self.assertEqual(got["attempts"], 0, got)
        client.upload_image.assert_not_called()
        client.submit.assert_not_called()

    def test_dispatch_revalidates_approval_and_route_after_upload(self):
        for change in ("revoke_reference", "change_prompt", "change_props"):
            with self.subTest(change=change):
                self.red["approved"] = True
                self.two["keyframe_t2i_prompt"] = "Establish the setting."
                self.group["props"]["cup"] = "left hand"
                a = self.assets()
                route = routing.plan_route(self.project, self.two, self.root, a)
                client = Mock()
                def upload(p):
                    if change == "revoke_reference":
                        self.red["approved"] = False
                    elif change == "change_prompt":
                        self.two["keyframe_t2i_prompt"] = "New prompt"
                    else:
                        self.group["props"]["cup"] = "right hand"
                    return p.name
                client.upload_image.side_effect = upload
                with patch.object(routing, "_live_checks"):
                    got = routing.execute_route(self.project, self.two, self.root, a, client=client,
                                                expected_route_id=route["route_id"])
                self.assertEqual(got["status"], "blocked", got)
                self.assertEqual(got["attempts"], 0, got)
                client.upload_image.assert_called()
                client.submit.assert_not_called()

    def test_approved_wardrobe_change_and_stale_route_mismatch(self):
        cached = self.assets()
        before = routing.plan_route(self.project, self.two, self.root, cached)
        self.two["production"]["continuity"]["change"] = {
            "approved": True, "reason": "jacket change",
            "reference_slots": [{"role": "wardrobe", "asset_id": "hero", "outfit": "blue"}]
        }
        after = self.assets()
        self.assertEqual(after["refs"][0]["sha256"], self.blue["sha256"])
        self.assertNotEqual(before["route_id"], routing.plan_route(self.project,self.two,self.root,after)["route_id"])
        client = Mock()
        routing.execute_route(self.project,self.two,self.root,cached,client=client,expected_route_id=before["route_id"])
        client.capabilities.assert_not_called()
