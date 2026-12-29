"""Exercise the identity study with an in-memory local-service double only."""
import csv
import io
from datetime import time
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

from PIL import Image

from ai_studio.cli import identity_study as study
from ai_studio.core.production import routing
from tests.integration.test_director_011_delivery import FakeComfy


def png(value, size=(96, 128)):
    output = io.BytesIO()
    Image.new("RGB", size, (value, 20, 40)).save(output, format="PNG")
    return output.getvalue()


class MockStills(FakeComfy):
    def __init__(self):
        super().__init__(study.read(study.REPO_ROOT / "workflows/image/production_qwen_ref_4_api.json"), None)

    def capabilities(self):
        caps = super().capabilities()
        caps["TextEncodeQwenImage21"]["input"]["optional"]["images"][1]["template"]["min"] = 0
        return caps

    def upload_image(self, path):
        self.uploaded.append(path.read_bytes())
        return path.name

    def read_output(self, entry):
        latent = self.jobs[-1]["5"]["inputs"]
        return png(len(self.jobs), (latent["width"], latent["height"]))


class IdentityStudyTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name).resolve()
        self.service = MockStills()
        for guard in (patch.object(study, "ROOT", self.base),
                      patch.object(routing, "LocalVisualClient", side_effect=AssertionError("offline tests only")),
                      patch("socket.create_connection", side_effect=AssertionError("network disabled"))):
            guard.start()
            self.addCleanup(guard.stop)
        self.originals = {"Lin": png(220), "Ning": png(120)}
        inputs = self.base / "inputs"
        inputs.mkdir()
        for actor, data in self.originals.items():
            (inputs / f"{actor}.png").write_bytes(data)
        study.freeze(inputs / "sources.json", {k: {"sha256": study._sha(v)} for k, v in self.originals.items()})

    def test_full_matrix_matches_conditioning_and_camera_except_for_references(self):
        with redirect_stdout(io.StringIO()):
            study.main(["prepare"])
            study.main([])
        self.assertFalse(list(self.base.rglob("approval.json")))
        results = study.read(self.base / "results.json")
        self.assertEqual(len(results), 48)
        self.assertEqual({r["status"] for r in results}, {"pending"})
        for kind, (root, plan) in study.plans(self.base).items():
            project = study.read(root / "project.json")
            self.assertEqual(len(plan["shots"]), 24)
            for row in plan["shots"]:
                shot = row["shot"]
                tag = shot["study"]
                _, prepared = routing._prepare(project, shot, root, row["assets"], None)
                graph = prepared[1]
                routing._qwen_wire(graph)
                encoded = graph["4"]["inputs"]
                text = encoded.pop("prompt")
                canvas = graph["5"]["inputs"]
                expected = (720, 1280) if kind == "comic" or tag["studio"] else (1280, 720)
                self.assertEqual((canvas["width"], canvas["height"]), expected)
                self.assertEqual(graph["6"]["inputs"]["seed"], tag["seed"])
                graph["8"]["inputs"].pop("filename_prefix")
                if tag["variant"] == "A":
                    self.assertFalse(row["assets"]["refs"])
                    self.assertNotIn("<image", text)
                    original, common = text, graph
                else:
                    self.assertTrue(text.endswith(original))
                    self.assertEqual([r["asset_id"] for r in row["assets"]["refs"]], tag["cast"])
                    for i, actor in enumerate(tag["cast"], 1):
                        self.assertIn(f"<image{i}> for {actor}", text)
                        self.assertEqual(encoded.pop(f"images.image_{i}"), [str(8+i), 0])
                        self.assertEqual(graph.pop(str(8+i))["class_type"], "LoadImage")
                    self.assertEqual({k: n["inputs"] for k, n in graph.items()},
                                     {k: n["inputs"] for k, n in common.items()})

    def test_isolated_side_retest_preserves_original_and_honors_cutoff(self):
        base = self.base / "trial"
        side = self.base / "trial-side-v2"
        with patch.object(study, "ROOT", base), redirect_stdout(io.StringIO()):
            for item in (self.base / "inputs").iterdir():
                study._new(base / "inputs" / item.name, item.read_bytes())
            legacy = study.read(study.CASES)
            for card in legacy["actors"].values():
                del card["profile"]
            legacy["views"]["side"] = "Original side direction."
            study.freeze(base / "cases.json", legacy)
            study.main(["prepare"])
            original = study.fingerprint(study.plans(base))
            study.main(["--side-only", "prepare"])
            batch = study.plans(side)
            study.run(batch, study.fingerprint(batch), "side", self.service, cutoff=time.min)
            self.assertEqual(self.service.jobs, [])
            self.assertEqual(study.fingerprint(study.plans(base)), original)
            self.assertNotEqual(study.fingerprint(batch), original)
            self.assertIn("Original side direction.", study.read(base / "mv/project.json")["shots"][4]["keyframe_t2i_prompt"])
        for kind, (_, plan) in batch.items():
            self.assertEqual(len(plan["shots"]), 4)
            actor = "Lin" if kind == "mv" else "Ning"
            for row in plan["shots"]:
                shot = row["shot"]
                self.assertEqual(shot["study"]["scene"], "side")
                text = shot["keyframe_t2i_prompt"]
                self.assertIn("Exactly one eye visible", text)
                self.assertIn("heels superimposed", text)
                self.assertIn(actor, text)
                self.assertNotIn("V-neck", text)
                self.assertNotIn("four flap pockets", text)
                self.assertEqual("<image1>" in text, shot["study"]["variant"] == "B")

    def short_batch(self):
        cases = study.read(study.CASES)
        cases["seeds"] = [42731]
        for kind in study.KINDS:
            cases[kind]["shots"] = cases[kind]["shots"][:1]
        path = self.base / "cases.json"
        study.freeze(path, cases)
        guard = patch.object(study, "CASES", path)
        guard.start()
        self.addCleanup(guard.stop)
        study.prepare(self.base)
        return study.plans(self.base)

    def test_stale_or_unapproved_inputs_never_dispatch(self):
        batch = self.short_batch()
        with self.assertRaisesRegex(ValueError, "approval"):
            study.run(batch, "wrong", "smoke", self.service)
        with self.assertRaisesRegex(ValueError, "Missing reviewed"):
            study.approved_views(self.base, dict(mv=42731, comic=42731))
        (self.base / "inputs/Ning.png").write_bytes(self.originals["Lin"])
        with self.assertRaisesRegex(ValueError, "Displayed original"):
            study.plans(self.base)
        (self.base / "inputs/Ning.png").write_bytes(self.originals["Ning"])
        (self.base / "comic/refs/Lin-front.png").write_bytes(self.originals["Ning"])
        with self.assertRaisesRegex(ValueError, "drift"):
            study.plans(self.base)
        self.assertFalse(list(self.base.rglob("approval.json")))
        self.assertEqual(self.service.jobs, [])

    def test_unknown_response_stops_without_resubmission(self):
        batch = self.short_batch()
        with patch.object(self.service, "wait", side_effect=RuntimeError("simulated timeout")):
            for _ in range(2):
                with redirect_stdout(io.StringIO()), self.assertRaisesRegex(ValueError, "submitted"):
                    study.run(batch, study.fingerprint(batch), "smoke", self.service)
        self.assertEqual(len(self.service.jobs), 1)

    def test_mock_upload_order_resume_and_explicit_three_view_selection(self):
        batch = self.short_batch()
        token = study.fingerprint(batch)
        with redirect_stdout(io.StringIO()):
            study.run(batch, token, "smoke", self.service)
            study.run(batch, token, "smoke", self.service)
            self.assertEqual(len(self.service.jobs), 4)
            self.assertEqual(self.service.uploaded, [self.originals[a] for a in ("Lin", "Ning", "Lin")])
            study.run(batch, token, "views", self.service)
            self.assertEqual(len(self.service.jobs), 16)
            study.main(["prepare-multi", "--accept-views", "42731", "42731"])
            self.assertEqual(len(self.service.jobs), 16)
            multi = study.plans(self.base, True)
            self.assertNotEqual(study.fingerprint(multi), token)
            study.run(multi, study.fingerprint(multi), "multi", self.service)
            study.main(["status"])
        self.assertEqual(len(self.service.jobs), 18)
        records = study.read(self.base / "results.json")
        self.assertEqual([r["status"] for r in records], ["rendered"]*18)
        for row in records[-2:]:
            roles = [r["reference_role"] for r in row["refs"]]
            self.assertEqual(roles, ["identity"]*len(row["cast"]) + ["identity", "wardrobe"])
            self.assertEqual([r["view"] for r in row["refs"]][-2:], ["side", "back"])
            for ref in row["refs"][-2:]:
                source = next(i for i in records if i["variant"] == "B" and i["scene"] == ref["view"]
                              and i["cast"][0] == row["cast"][0])
                self.assertEqual(source["artifact"]["sha256"], ref["sha256"])
        self.assertEqual(self.service.jobs[-1]["4"]["inputs"]["images.image_4"], ["12", 0])
        page = (self.base / "comparison.html").read_text(encoding="utf-8")
        self.assertIn("candidate.png", page)
        self.assertIn("mv · 三视图 · 42731 · B", page)
        with (self.base / "review-template.csv").open(encoding="utf-8-sig", newline="") as handle:
            scores = list(csv.DictReader(handle))
        self.assertEqual(len(scores), 21)
        self.assertEqual({r["face"] for r in scores if r["scene"] == "back"}, {"NA"})
        self.assertEqual([r["actor"] for r in scores if r["project"] == "comic-multi"], ["Ning", "Lin"])
