"""Only verified, distinctly editorial whole-shot candidates are projected."""
from pathlib import Path
from types import SimpleNamespace
from tempfile import TemporaryDirectory
import hashlib
import json
import unittest
from unittest.mock import patch

from ai_studio.core.production import director_phase, layer_candidates, pipeline
from ai_studio.web.reads import model, paths, production
from ai_studio.web.reads.delivery import progress_view


class EditorialWorkbenchTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.pid, self.lid, self.aid, self.parent = "b"*64, "c"*64, "d"*32, "e"*32
        self.route = {"route_id": "f"*64, "render_frames": 29,
                      "timing": {"frames": 24}, "director_source": {"sha256": "1"*64}}
        self.plan = {"plan_id": self.pid, "director_phase": "video",
                     "shots": [{"shot_id": 1, "route": self.route}]}
        self.project = {"production": {"kind": "comic"}}
        self.put("project.json", json.dumps(self.project).encode())
        self.rel = f"output/production/editorials/1/{self.lid}/candidate.mp4"
        self.media = b"\x00\x00\x00\x10ftypmp42\x00\x00\x00\x00"
        self.artifact = {"path": self.rel, "sha256": self.put(self.rel, self.media), "kind": "video"}
        self.layer = {"kind": "editorial-replacement", "layer_id": self.lid, "plan_id": self.pid,
                      "parent_attempt_id": self.parent, "retained_frames": [0, 24], "registered_ns": 1,
                      "artifact": self.artifact, "shot_id": 1,
                      "spec": {"artifact": {"path": "source/replaced.mp4", "sha256": "2"*64},
                               "sources": [{"role": "job-history", "path": "source/worker.json", "sha256": "3"*64}],
                               "authorization": "private authorization", "reason": "private explanation"}}
        self.take = {"artifact": self.artifact, "layer": self.layer}

    def put(self, rel, data):
        path = self.root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        return hashlib.sha256(data).hexdigest()

    def test_only_registered_current_kind_and_exact_sha_can_be_previewed(self):
        digest = self.artifact["sha256"]
        with (patch.object(production, "saved_plan", return_value=self.plan),
              patch.object(production, "_check_video_workflows"),
              patch.object(director_phase, "_approved_review", return_value=self.plan),
              patch.object(pipeline, "_receipts", return_value=[]),
              patch.object(layer_candidates, "for_shot", return_value=[self.take]) as registry):
            with model.open_media(self.root, self.rel, expected_sha256=digest) as (handle, _):
                self.assertEqual(handle.read(), self.media)
            self.assertEqual(registry.call_args.kwargs["only_layer"], self.lid)
            for rel, sha in ((self.rel, None), (self.rel, "a"*64),
                             (self.rel.upper(), digest), ("source/replaced.mp4", digest)):
                with self.subTest(rel=rel, sha=sha), self.assertRaises((OSError, paths.ReadBoundary)):
                    with model.open_media(self.root, rel, expected_sha256=sha):
                        self.fail("unbound media was opened")
            registry.return_value = [dict(self.take, layer=dict(self.layer, kind="fixed-matte"))]
            with self.assertRaises(paths.ReadBoundary), model.open_media(self.root, self.rel, expected_sha256=digest):
                self.fail("fixed-matte registered on an editorial path")
            registry.return_value = []
            with self.assertRaises(paths.ReadBoundary), model.open_media(self.root, self.rel, expected_sha256=digest):
                self.fail("missing or stale ledger entry was accepted")

    def test_http_checks_exact_sha_of_the_open_handle(self):
        from fastapi import HTTPException
        from ai_studio.web.media_http import serve_media

        request = SimpleNamespace(headers={}, method="HEAD")
        digest = self.artifact["sha256"]
        with (patch.object(production, "saved_plan", return_value=self.plan),
              patch.object(production, "_check_video_workflows"),
              patch.object(director_phase, "_approved_review", return_value=self.plan),
              patch.object(pipeline, "_receipts", return_value=[]),
              patch.object(layer_candidates, "for_shot", return_value=[self.take])):
            self.assertEqual(serve_media(request, self.root, self.rel, digest).status_code, 200)
            self.put(self.rel, self.media[:-1]+b"X")
            with self.assertRaises(HTTPException) as exc:
                serve_media(request, self.root, self.rel, digest)
            self.assertEqual(exc.exception.status_code, 409)

    def test_authored_inputs_invalidate_observation_without_inventory_exposure(self):
        self.put("source/replaced.mp4", self.media)
        self.put("source/worker.json", b"{}")
        sha = self.put("outside_authored_inventory/approved.png", b"frozen still")
        self.route["director_source"] = {"path": "outside_authored_inventory/approved.png", "sha256": sha}
        self.layer["spec"]["sources"].extend([
            {"role": "source-media", **self.route["director_source"]},
            {"role": "source-media", "path": "outside_authored_inventory/ignored.png",
             "sha256": self.put("outside_authored_inventory/ignored.png", b"unapproved")},
        ])
        self.put(f"output/production/layer_candidates/{self.pid}/1/{self.aid}.json",
                 pipeline._bytes(self.layer))
        with patch.object(production, "saved_plan", return_value=self.plan):
            before = production.layer_observation(self.root, "revision")
            self.assertEqual({name for name, _ in before}, {"source/replaced.mp4", "source/worker.json", "outside_authored_inventory/approved.png"})
            self.put("source/worker.json", b'{"updated":1}')
            self.assertNotEqual(before, production.layer_observation(self.root, "revision"))
            (self.root/"source/worker.json").unlink()
            self.assertEqual([name for name, _ in production.layer_observation(self.root, "revision")],
                             ["outside_authored_inventory/approved.png", "source/replaced.mp4"])
        public = json.dumps(production._derived_view(self.layer))
        for private in ("worker.json", "private authorization", "private explanation", "replaced.mp4"):
            self.assertNotIn(private, public)
        self.assertIn("editorial-replacement", public)

    def test_mix_cache_observes_only_current_canonical_receipt_pins(self):
        from ai_studio.core.production.editorial_mix import KIND

        def make_pin(name):
            return {"path": name, "sha256": self.put(name, b"fixture")}

        mix, cue = make_pin("source/mix.wav"), make_pin("source/cue.wav")
        dialogue, picture = make_pin("source/voice.flac"), make_pin("source/picture.mp4")
        record = {"kind": KIND, "plan_id": self.pid, "spec": {"mix": mix, "cues": [cue]},
                  "approved_dialogue": [dialogue], "picture_files": [picture]}
        data = pipeline._bytes(record)
        mid = hashlib.sha256(data).hexdigest()
        folder = f"output/production/director/editorial_mixes/{self.pid}"
        self.put(f"{folder}/{mid}.json", data)
        forged = dict(record, spec={"mix": make_pin("source/not-a-mix.wav"), "cues": []})
        self.put(f"{folder}/{'f'*64}.json", pipeline._bytes(forged))
        with patch.object(production, "saved_plan", return_value=self.plan):
            before = production.editorial_mix_observation(self.root, "revision")
            self.assertEqual({name for name, _ in before}, {pin["path"] for pin in (mix, cue, dialogue, picture)})
            self.put(cue["path"], b"changed size")
            self.assertNotEqual(before, production.editorial_mix_observation(self.root, "revision"))
        with patch.object(production, "saved_plan", return_value=dict(self.plan, plan_id="a"*64)):
            self.assertEqual(production.editorial_mix_observation(self.root, "revision"), [])

    def test_whole_shot_needs_exact_dual_review_and_not_native_padded_frames(self):
        projected = production._derived_view(self.layer)
        row = {"type": "production", "shot_id": 1, "stage": "video", "plan_id": self.pid,
               "path": self.rel, "sha256": self.artifact["sha256"], "attempt_id": self.aid,
               "status": "needs_human_qc", "route_id": self.route["route_id"], "layer": projected}
        card = {"shot_id": 1, "attempt_id": self.aid, "route_id": self.route["route_id"],
                "visual_review_route": self.route, "layer": projected,
                "latest_attempt": {"status": "rendered", "attempt_id": self.parent, "plan_id": self.pid}}
        formal = {"status": "ready", "plan_id": self.pid, "approval_status": "approved", "shots": [card]}
        def progress():
            return progress_view(self.root, formal, [row], [card], {"phase": "video"}, {"formal_exports": []})[0]
        pending = progress()
        self.assertEqual((pending["candidate_shots"], pending["review_required_shots"], pending["go_shots"]), (1, 1, 0))
        review = {"schema_version": 2, "basis": "declared-actual-video-observations",
                  "visual_result": "pass", "visual_notes": "Visible motion stays on the same side",
                  "dual_agent_visual": True, "independent_notes": "At the cut the character keeps orientation",
                  "plan_id": self.pid, "shot_id": 1, "attempt_id": self.aid, "job_id": None,
                  "source_sha256": self.route["director_source"]["sha256"],
                  "artifact": self.artifact, "generated_frames": 24, "edit_frames": 24, "layer": projected}
        qp = f"output/production/video_visual_qc/{self.pid}/01-{self.aid}.json"
        self.put(qp, pipeline._bytes(review))
        self.assertEqual(progress()["go_shots"], 1)
        self.put(qp, pipeline._bytes(dict(review, generated_frames=29)))
        self.assertEqual(progress()["shots"][0]["qc_status"], "mismatch")
        self.put(qp, pipeline._bytes(dict(review, independent_notes=review["visual_notes"])))
        self.assertEqual(progress()["go_shots"], 0)
