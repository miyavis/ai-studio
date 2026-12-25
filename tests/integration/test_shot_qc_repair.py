"""Shot QC and non-executing repair proposals against pinned production graphs."""
import contextlib
import copy
import hashlib
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from PIL import Image
from ai_studio.core.production.assets import plan_assets
from ai_studio.core.production.qc import inspect_shot
from ai_studio.core.production.routing import plan_route
from tests.unit.test_qwen_visual_080 import fixture


REPO = Path(__file__).resolve().parents[2]


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


class ShotRepairTests(unittest.TestCase):
    def setUp(self):
        workspace = tempfile.TemporaryDirectory()
        self.addCleanup(workspace.cleanup)
        self.root = Path(workspace.name)
        self.project, self.shot = fixture(self.root)
        self.slots = self.shot["production"]["assets"]["reference_slots"]
        self.shot["production"].update(workflow="qwen-ref-2")
        self.shot["production"]["assets"]["reference_slots"] = [self.slots[0], self.slots[3]]
        self.project["shots"] = [self.shot]
        self.project["production"].update(width=720, height=1280, workflows={})
        sources = {
            "qwen-ref-2": ("production-visual", "production_qwen_ref_2_api.json"),
            "qwen-ref-3": ("production-visual", "production_qwen_ref_3_api.json"),
            "qwen-repair": ("production-visual", "production_qwen_masked_repair_api.json"),
            "qwen-fun-depth": ("production-control", "production_control_qwen_fun_api.json"),
        }
        for key, (example, filename) in sources.items():
            project = json.loads((REPO / "examples" / example / "project.json").read_text(encoding="utf-8"))
            wf = project["production"]["workflows"][key]
            wf["path"] = filename
            path = self.root / filename
            path.write_bytes((REPO / "workflows" / "image" / filename).read_bytes())
            wf["sha256"] = digest(path)
            self.project["production"]["workflows"][key] = wf
        self.route = self.make_route(self.shot)
        self.assertEqual(self.route["status"], "ready", self.route)
        self.attempt = {
            "status": "rendered", "shot_id": 1, "render_id": "e" * 32,
            "plan_id": "a" * 64, "attempt_id": "d" * 32, "route_id": self.route["route_id"],
        }
        self.artifact = self.root / ("output/production/candidates/1/" + "e" * 32 + "/candidate.png")
        self.artifact.parent.mkdir(parents=True)
        Image.new("RGB", (720, 1280), "red").save(self.artifact)
        self.attempt["artifact"] = self.asset(self.artifact) | {"kind": "image"}
        del self.attempt["artifact"]["approved"]
        self.mask = self.root / "mask.png"
        mask = Image.new("L", (720, 1280))
        mask.paste(255, (200, 200, 300, 300))
        mask.save(self.mask)

    def asset(self, path):
        return {"path": path.relative_to(self.root).as_posix(), "sha256": digest(path), "approved": True}

    def make_route(self, shot):
        return plan_route(self.project, shot, self.root, plan_assets(self.project, shot, self.root))

    def repair(self, defect, **kw):
        from ai_studio.core.production.repair import plan_shot_repair

        return plan_shot_repair(self.project, self.shot, self.root, self.route,
                                self.attempt, defect, attempts=kw.pop("attempts", 1), plan_id="a" * 64, **kw)

    def test_manual_profiles_never_report_detected_semantic_pass(self):
        for category, key in (("dialogue", "eyeline"), ("action", "action_silhouette"),
                              ("establishing", "geography"), ("standard", "prop_readability")):
            with self.subTest(category=category):
                route = self.route | {"category": category}
                if category == "standard":
                    route["director_camera"] = {"camera": {"shot_size": "insert", "angle": "high"}}
                result = inspect_shot(self.project, self.shot, self.root, self.attempt["artifact"], route)
                self.assertEqual(result["status"], "needs_review")
                self.assertEqual(result["metrics"]["objective_status"], "pass")
                checklist = result.get("manual_review", {})
                rows = {row["id"]: row for row in checklist.get("checks", [])}
                self.assertIn(key, rows)
                self.assertTrue(all(row["status"] == "needs_review" for row in rows.values()))
                if category == "standard":
                    self.assertIn("camera_intent", rows)

    def test_local_repair_pins_candidate_and_preserves_immutable_original(self):
        original = copy.deepcopy(self.project)
        mask = self.asset(self.mask)
        result = self.repair("face", target_workflow="qwen-repair", repair_assets={"mask": mask})
        self.assertEqual(result["status"], "ready", result)
        self.assertFalse(result["automatic"])
        self.assertIsNone(result["preview"])
        self.assertEqual(result["candidate"]["sha256"], self.attempt["artifact"]["sha256"])
        proposal = result["full_quality"]["shot_production"]
        self.assertEqual(proposal["assets"]["repair"]["source"]["path"], self.attempt["artifact"]["path"])
        self.assertEqual(proposal["assets"]["repair"]["mask"], mask)
        self.assertEqual(self.make_route(self.shot | {"production": proposal})["status"], "ready")
        self.assertEqual(self.project, original)
        self.assertEqual(digest(self.artifact), self.attempt["artifact"]["sha256"])
        self.assertFalse((self.root / "project.json").exists())

    def test_mask_approval_and_content_hash_required(self):
        for override in ({"approved": False}, {"approved": 1}, {"sha256": "a" * 64}, {"path": "../escaped.png"}):
            with self.subTest(override=override):
                mask = self.asset(self.mask) | override
                result = self.repair("hand", target_workflow="qwen-repair", repair_assets={"mask": mask})
                self.assertEqual(result["status"], "blocked", result)

    def test_tampered_mismatched_or_failed_candidate_cannot_be_a_source(self):
        original = copy.deepcopy(self.attempt)
        params = {"target_workflow": "qwen-repair", "repair_assets": {"mask": self.asset(self.mask)}}
        for override in ({"route_id": "f" * 64}, {"shot_id": 2}, {"status": "failed"}, {"plan_id": "invalid"},
                         {"artifact": self.asset(self.root / "front.png") | {"kind": "image"}}):
            self.attempt = original | override
            self.assertEqual(self.repair("face", **params)["status"], "blocked", override)
        self.attempt = original
        self.artifact.write_bytes(b"tampered")
        self.assertEqual(self.repair("face", **params)["status"], "blocked")
        Image.new("RGB", (720, 1280), "black").save(self.artifact)
        self.attempt["artifact"]["sha256"] = digest(self.artifact)
        self.assertEqual(self.repair("face", **params)["status"], "blocked")

    def test_wardrobe_bound_in_both_routes_and_preview_is_really_lower_resolution(self):
        result = self.repair("wardrobe", target_workflow="qwen-ref-3",
                             repair_assets={"reference_slots": [self.slots[i] for i in (0, 2, 3)]})
        self.assertEqual(result["status"], "ready", result)
        preview = result["preview"]
        self.assertIsNotNone(preview, result)
        self.assertEqual(preview["width"] * 1280, preview["height"] * 720)
        self.assertLess(preview["width"], 720)
        self.assertLess(preview["height"], 1280)
        self.assertNotEqual(preview["route_id"], result["full_quality"]["route_id"])
        for phase in (preview, result["full_quality"]):
            proposed = self.shot | {"production": phase["shot_production"]}
            self.assertEqual(self.make_route(proposed)["route_id"], phase["route_id"])
            records = plan_assets(self.project, proposed, self.root)["refs"]
            self.assertEqual([r["reference_role"] for r in records], ["identity", "wardrobe", "scene"])

    def test_wrong_workflow_and_exhausted_budget_fail_closed(self):
        inputs = {"mask": self.asset(self.mask)}
        self.assertEqual(self.repair("prop", target_workflow="qwen-ref-2", repair_assets=inputs)["status"], "blocked")
        self.assertEqual(self.repair("prop", target_workflow="qwen-repair", repair_assets=inputs,
                                     attempts=3)["status"], "blocked")

    def test_preview_omitted_with_only_one_attempt_left(self):
        result = self.repair("wardrobe", target_workflow="qwen-ref-3", attempts=2,
                             repair_assets={"reference_slots": [self.slots[i] for i in (0, 2, 3)]})
        self.assertEqual(result["status"], "ready", result)
        self.assertIsNone(result["preview"])
        self.assertTrue(result["preview_reason"])

    def test_geometry_never_drops_references_to_make_a_route_pass(self):
        path = self.root / "depth.png"
        Image.new("L", (720, 1280), 22).save(path)
        inputs = {"controls": {"depth": self.asset(path)}}
        result = self.repair("depth", target_workflow="qwen-fun-depth", repair_assets=inputs)
        self.assertEqual(result["status"], "blocked", result)
        self.assertIsNone(result.get("full_quality"))

    def test_timing_of_an_image_returns_no_motion_route(self):
        self.assertEqual(self.repair("timing")["status"], "blocked")
        self.assertEqual(self.repair("motion", target_workflow="qwen-ref-2")["status"], "blocked")

    def test_geometry_replacement_checks_the_actual_binding_without_downscaling(self):
        old = self.root / "old-depth.png"
        new = self.root / "new-depth.png"
        Image.new("L", (720, 1280), 10).save(old)
        Image.new("L", (720, 1280), 72).save(new)
        self.shot["cast"].clear()
        del self.shot["scene_id"]
        self.shot["production"] = {"workflow": "qwen-fun-depth", "assets": {"controls": {"depth": self.asset(old)}}}
        self.route = self.make_route(self.shot)
        self.assertEqual(self.route["status"], "ready", self.route)
        self.attempt["route_id"] = self.route["route_id"]
        result = self.repair("depth", repair_assets={"controls": {"depth": self.asset(new)}})
        self.assertEqual(result["status"], "ready", result)
        self.assertIsNone(result["preview"])
        proposed = self.shot | {"production": result["full_quality"]["shot_production"]}
        self.assertEqual(self.make_route(proposed)["route_id"], result["full_quality"]["route_id"])
        self.assertNotEqual(self.route["route_id"], result["full_quality"]["route_id"])
        self.assertEqual(plan_assets(self.project, proposed, self.root)["controls"]["depth"]["sha256"], digest(new))
        self.assertEqual(self.repair("depth")["status"], "blocked")  # No identical-input reroll.

    def test_mostly_white_local_mask_does_not_become_a_global_reroll(self):
        mask = Image.new("L", (720, 1280), 255)
        mask.putpixel((0, 0), 0)
        mask.save(self.mask)
        result = self.repair("hand", target_workflow="qwen-repair", repair_assets={"mask": self.asset(self.mask)})
        self.assertEqual(result["status"], "blocked", result)
        self.assertIsNone(result["full_quality"])

    def test_cli_candidate_approval_and_immutability(self):
        from ai_studio.cli.production import main
        from tests.integration.test_production_integration import Service

        graph = {
            "1": {"class_type": "LoadImage", "inputs": {"image": "fixture.png"}},
            "2": {"class_type": "SaveImage", "inputs": {"images": ["1", 0], "filename_prefix": "fixture"}},
        }
        copy_graph = self.root / "copy.json"
        copy_graph.write_text(json.dumps(graph), encoding="utf-8")
        self.project["production"]["workflows"]["copy"] = {
            "version": "fixture", "sha256": digest(copy_graph), "path": "copy.json",
            "bindings": {"ref_1": {"node": "1", "input": "image"}},
            "output": {"node": "2", "key": "images", "media_type": "image"},
        }
        self.shot.update(cast=[], production={"workflow": "copy"})
        # The copy graph must return the actual approved scene's full-sized pixels.
        # The generic reference fixture starts as 16x12, unlike the repair baseline.
        (self.root / "street.png").write_bytes(self.artifact.read_bytes())
        config = self.root / "project.json"
        config.write_text(json.dumps(self.project), encoding="utf-8")

        def run(*args, exit_code=0):
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                code = main([str(self.root), *args])
            result = json.loads(buf.getvalue())
            self.assertEqual(code, exit_code, result)
            return result

        plan_id = run("plan")["plan_id"]
        run("review", plan_id)
        run("approve", plan_id)
        service = Service(self.artifact.read_bytes())
        with patch("ai_studio.core.production.routing.LocalVisualClient", return_value=service):
            take = run("render", "1", plan_id)
            original = {path: digest(path) for path in self.root.rglob("*") if path.is_file()}
            params = ("repair-plan", "1", take["attempt_id"], "prop", "--workflow", "qwen-repair",
                      "--repair-assets", json.dumps({"mask": self.asset(self.mask)}))
            result = run(*params)
            self.assertEqual(result["candidate"]["plan_id"], plan_id)
            self.assertEqual(result["candidate"]["sha256"], take["artifact"]["sha256"])
            self.assertEqual({path: digest(path) for path in self.root.rglob("*") if path.is_file()}, original)
            self.assertEqual(len(service.jobs), 1)
            self.project["title"] = "changed plan"
            config.write_text(json.dumps(self.project), encoding="utf-8")
            run(*params, exit_code=2)
            self.assertEqual(len(service.jobs), 1)

    def test_wardrobe_prompt_repair_preserves_locked_wardrobe_and_depth_at_full_size(self):
        coat = self.root / "coat.png"
        ref = self.project["visual_assets"]["characters"]["hero"]["references"][2]
        ref["sha256"] = digest(coat)
        depth = self.root / "depth.png"
        Image.new("L", (720, 1280), 90).save(depth)
        self.project["production"]["continuity"] = {"groups": {
            "storefront": {"reference_slots": [self.slots[2]]},
        }}
        wf = copy.deepcopy(self.project["production"]["workflows"]["qwen-fun-depth"])
        template = "production_qwen_fun_ref_1_api.json"
        (self.root / template).write_bytes((REPO / "workflows" / "image" / template).read_bytes())
        wf.update(path=template, sha256=digest(self.root / template))
        wf["bindings"]["ref_1"] = {"node": "12", "input": "image"}
        self.project["production"]["workflows"]["locked-depth-wardrobe"] = wf
        del self.shot["scene_id"]
        self.shot["production"] = {
            "workflow": "locked-depth-wardrobe", "continuity": {"group": "storefront"},
            "assets": {"controls": {"depth": self.asset(depth)}},
        }
        self.route = self.make_route(self.shot)
        self.assertEqual(self.route["status"], "ready", self.route)
        self.attempt["route_id"] = self.route["route_id"]
        self.assertEqual(self.repair("wardrobe")["status"], "blocked")  # no-op
        result = self.repair("wardrobe", repair_assets={"prompt": "Keep the approved ochre coat."})
        self.assertEqual(result["status"], "ready", result)
        self.assertIsNone(result["preview"])
        locked = result["full_quality"]["shot_production"]
        self.assertEqual(locked["continuity"], {"group": "storefront"})
        self.assertEqual(locked["assets"]["controls"]["depth"], self.asset(depth))
        self.assertNotIn("reference_slots", locked["assets"])
        eid = result["full_quality"]["route_id"]
        proposed = self.shot | {"production": locked}
        proposed_project = self.project | {"shots": [proposed]}
        assets = plan_assets(proposed_project, proposed, self.root)
        self.assertEqual(assets["refs"][0]["sha256"], digest(coat))
        self.assertEqual(plan_route(proposed_project, proposed, self.root, assets)["route_id"], eid)
        self.assertEqual(self.repair("wardrobe", repair_assets={"reference_slots": [self.slots[2]]})["status"], "blocked")
        self.assertEqual(self.repair("face", repair_assets={"mask": self.asset(self.mask)})["status"], "blocked")

    def test_video_advice_only_on_real_silent_candidate_with_wired_motion_prompt(self):
        from ai_studio.core.media.utils import ffprobe_bin, run_ffmpeg

        if not ffprobe_bin():
            self.skipTest("ffprobe is required for real silent-video QC")
        self.shot["cast"].clear()
        del self.shot["scene_id"]
        self.shot["production"] = {"workflow": "wan", "assets": {
            "storyboard_frame": self.asset(self.root / "front.png"),
        }}
        graph = {
            "1": {"class_type": "LoadImage", "inputs": {"image": "approved.png"}},
            "2": {"class_type": "CLIPTextEncode", "inputs": {"text": "original"}},
            "3": {"class_type": "CLIPTextEncode", "inputs": {"text": "negative"}},
            "4": {"class_type": "WanImageToVideo", "inputs": {
                "start_image": ["1", 0], "positive": ["2", 0], "negative": ["3", 0],
            }},
            "5": {"class_type": "KSampler", "inputs": {
                "latent_image": ["4", 2], "positive": ["4", 0], "negative": ["4", 1],
            }},
            "6": {"class_type": "VAEDecode", "inputs": {"samples": ["5", 0]}},
            "7": {"class_type": "CreateVideo", "inputs": {"images": ["6", 0], "fps": 24}},
            "8": {"class_type": "SaveVideo", "inputs": {"video": ["7", 0], "filename_prefix": "fixture"}},
        }
        graph_path = self.root / "wan.json"
        graph_path.write_text(json.dumps(graph), encoding="utf-8")
        self.project["production"]["workflows"]["wan"] = {
            "version": "static-fixture", "sha256": digest(graph_path), "path": "wan.json",
            "bindings": {"source": {"node": "1", "input": "image"}, "prompt": {"node": "2", "input": "text"}},
            "output": {"node": "8", "key": "videos", "media_type": "video"},
        }
        self.route = self.make_route(self.shot)
        self.assertEqual(self.route["status"], "ready", self.route)
        video = self.artifact.with_suffix(".mp4")
        run_ffmpeg(("-v", "error", "-loop", "1", "-framerate", "24", "-i", self.artifact, "-vf",
                    "scale=96:96", "-t", "1", "-an", "-c:v", "libx264", "-pix_fmt", "yuv420p", video),
                   timeout=30)
        self.attempt.update(route_id=self.route["route_id"], artifact={
            "path": video.relative_to(self.root).as_posix(), "sha256": digest(video), "kind": "video",
        })
        result = self.repair("motion", repair_assets={"prompt": "Truck slightly left, then hold."})
        self.assertEqual(result["status"], "ready", result)
        self.assertEqual(result["action"], "motion_reroute")
        self.assertIsNone(result["preview"])
        self.assertEqual(self.repair("timing")["status"], "needs_review")
        # A merely connected negative text port is not evidence that the user prompt drives motion.
        bad_wf = self.project["production"]["workflows"]["wan"] | {
            "bindings": {"source": {"node": "1", "input": "image"}, "prompt": {"node": "3", "input": "text"}}
        }
        self.project["production"]["workflows"]["bad-wan"] = bad_wf
        self.assertEqual(self.repair("motion", repair_assets={"prompt": "Truck left."},
                                     target_workflow="bad-wan")["status"], "blocked")

        graph["9"] = {"class_type": "ConditioningCombine", "inputs": {
            "conditioning_1": ["3", 0], "conditioning_2": ["2", 0],
        }}
        graph["4"]["inputs"]["negative"] = ["9", 0]
        combined = self.root / "combined-wan.json"
        combined.write_text(json.dumps(graph), encoding="utf-8")
        self.project["production"]["workflows"]["combined-wan"] = (
            self.project["production"]["workflows"]["wan"]
            | {"path": combined.name, "sha256": digest(combined)}
        )
        self.assertEqual(self.repair("motion", repair_assets={"prompt": "Truck left."},
                                     target_workflow="combined-wan")["status"], "blocked")

    def test_alias_or_workflow_metadata_only_does_not_spend_retry_budget(self):
        baseline = self.project["production"]["workflows"]["qwen-ref-2"]
        graph = json.loads((self.root / baseline["path"]).read_text(encoding="utf-8"))
        graph["8"]["inputs"]["filename_prefix"] = "other-prefix"
        graph["8"]["_meta"] = {"title": "relabel only"}
        alias = self.root / "alias.json"
        alias.write_text(json.dumps(graph), encoding="utf-8")
        self.project["production"]["workflows"]["alias"] = baseline | {
            "path": alias.name, "sha256": digest(alias), "version": "relabel"
        }
        result = self.repair("identity", target_workflow="alias")
        self.assertEqual(result["status"], "blocked", result)
        self.assertIsNone(result["full_quality"])

    def test_renumbered_graph_is_not_a_repair_but_changed_sampler_is(self):
        baseline = self.project["production"]["workflows"]["qwen-ref-2"]
        graph = json.loads((self.root / baseline["path"]).read_text(encoding="utf-8"))
        ids = {node: str(int(node) + 100) for node in graph}

        def renumber(value):
            if isinstance(value, list):
                return [ids[value[0]], value[1]]
            if isinstance(value, dict):
                return {key: renumber(v) for key, v in value.items()}
            return value

        renamed = {
            ids[node]: {"class_type": spec["class_type"], "inputs": renumber(spec["inputs"])}
            for node, spec in reversed(list(graph.items()))
        }
        wf = copy.deepcopy(baseline)
        for bind in wf["bindings"].values():
            bind["node"] = ids[bind["node"]]
        wf["output"]["node"] = ids[wf["output"]["node"]]
        alias = self.root / "renumbered.json"
        wf["path"] = alias.name
        self.project["production"]["workflows"]["renumbered"] = wf

        def save():
            alias.write_text(json.dumps(renamed), encoding="utf-8")
            wf["sha256"] = digest(alias)

        save()
        unchanged = self.repair("identity", target_workflow="renumbered")
        self.assertEqual(unchanged["status"], "blocked", unchanged)
        self.assertIsNone(unchanged["full_quality"])
        renamed["106"]["inputs"]["steps"] += 1
        save()
        repaired = self.repair("identity", target_workflow="renumbered")
        self.assertEqual(repaired["status"], "ready", repaired)

    def test_seed_only_does_not_qualify_as_targeted_repair(self):
        # Existing registry binds seed from project settings. Register an otherwise
        # identical graph with a fixed but different seed.
        baseline = self.project["production"]["workflows"]["qwen-ref-2"]
        graph = json.loads((self.root / baseline["path"]).read_text(encoding="utf-8"))
        wf = copy.deepcopy(baseline)
        del wf["bindings"]["seed"]
        graph["6"]["inputs"]["seed"] = 999
        alias = self.root / "seed-only.json"
        alias.write_text(json.dumps(graph), encoding="utf-8")
        wf.update(path=alias.name, sha256=digest(alias))
        self.project["production"]["workflows"]["seed-only"] = wf
        result = self.repair("identity", target_workflow="seed-only")
        self.assertEqual(result["status"], "blocked", result)
        advised = self.repair("identity", target_workflow="seed-only",
                              repair_assets={"prompt": "Use the approved character's face."})
        self.assertEqual(advised["status"], "ready", advised)

    def test_qc_luma_comparison_respects_explicit_continuity_group_boundaries(self):
        from ai_studio.core.production.qc import summarize_qc

        for name, level in (("dim.png", 45), ("bright.png", 200)):
            Image.new("RGB", (96, 96), (level, level, level)).save(self.root / name)

        def result(sid, filename, group=None, scene=None, legacy_group=None):
            shot = {"shot_id": sid, "scene_id": scene, "production": {}}
            if group is not None:
                shot["production"]["continuity"] = {"group": group}
            if legacy_group is not None:
                shot["production"]["continuity_group"] = legacy_group
            return inspect_shot({}, shot, self.root, filename)

        first = result(1, "dim.png", group="shop")
        second = result(2, "bright.png", group="shop")
        flags = summarize_qc([first, second])["continuity_flags"]
        self.assertEqual([(1, 2)], [(flag["from_shot"], flag["to_shot"]) for flag in flags])
        self.assertTrue(all(flag["status"] == "needs_review" for flag in flags))

        first = result(1, "dim.png", group="shop", scene="street", legacy_group="legacy")
        for second in (result(2, "bright.png", group="different", scene="street", legacy_group="legacy"),
                       result(2, "bright.png", scene="street", legacy_group="shop")):
            self.assertEqual(summarize_qc([first, second])["continuity_flags"], [])
        legacy_first = result(1, "dim.png", scene="street")
        legacy_next = result(2, "bright.png", scene="street")
        self.assertTrue(summarize_qc([legacy_first, legacy_next])["continuity_flags"])
