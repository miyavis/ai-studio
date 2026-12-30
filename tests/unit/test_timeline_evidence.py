"""Backend-owned timeline evidence, without touching media or production commands."""
from copy import deepcopy
import unittest

from ai_studio.web.reads.timeline import timeline_evidence

H = "a" * 64
B = "b" * 64


def finished(kind="mv"):
    shots = [{"shot_id": i} for i in range(1, 4)]
    row = {"verified": True, "current_plan": True, "plan_id": H,
           "current_soundtrack": True, "export_id": H, "sha256": H, "path": "output/base.mp4"}
    return {"kind": kind, "shots": shots,
            "project": {"production": {"director": {"phase": "video", "frames_id": H}}},
            "flow": {"visual": {"director_stills": {"verified": True, "frames_id": H,
                "still_plan_id": H, "selected_count": 3, "shot_ids": [1, 2, 3]}}},
            "production": {"status": "ready", "approval_status": "approved", "plan_id": H},
            "delivery": {"status": "verified", "formal_exports": [row],
                         "independent": [dict(row, visual_qc_go=True)]},
            "shot_progress": {"stage": "video", "proof_status": "verified",
                "plan_id": H, "total": 3, "selection_status": "verified", "go_shots": 1,
                "candidate_shots": 3, "selected_shots": 3, "needs_repair_shots": 0,
                "postproduction_required_shots": 1, "failed_shots": 0, "inflight_shots": 0,
                "review_required_shots": 1, "pending_shots": 0,
                "shots": [{"shot_id": i, "selected": True, "current": True, "qc_status": state}
                          for i, state in enumerate(("pass", "postproduction_required", "needs_review"), 1)]}}


class TimelineEvidenceTest(unittest.TestCase):
    def test_independent_mv_keeps_raw_counts_and_requires_exact_selection(self):
        snapshot = finished()
        proof = timeline_evidence(snapshot)
        self.assertEqual(proof["video_completion"], "independent_mv")
        self.assertEqual(proof["progress"]["go"], 1)
        self.assertEqual(proof["progress"]["post"], 1)
        self.assertEqual(proof["progress"]["review"], 1)
        self.assertEqual(proof["stills"]["ids"], [1, 2, 3])
        for mutation in (
            lambda s: s["delivery"]["independent"][0].update(export_id=B),
            lambda s: s["delivery"]["formal_exports"][0].update(current_plan=False),
            lambda s: s["delivery"]["independent"][0].update(plan_id=B),
            lambda s: s["shot_progress"].update(plan_id=B),
            lambda s: s["shot_progress"].update(selection_status="multiple_exports"),
            lambda s: s["shot_progress"]["shots"][0].update(shot_id=42),
            lambda s: s["shot_progress"]["shots"][0].update(qc_status="mismatch"),
            lambda s: s["production"].update(status="blocked"),
            lambda s: s["production"].update(unresolved_attempts=[{"shot_id": 1}]),
        ):
            changed = deepcopy(snapshot)
            mutation(changed)
            self.assertIsNone(timeline_evidence(changed)["video_completion"])

    def test_comic_needs_all_go_and_exact_current_audio_for_delivery(self):
        snapshot = finished("comic")
        self.assertIsNone(timeline_evidence(snapshot)["video_completion"])
        p = snapshot["shot_progress"]
        p.update(go_shots=3, postproduction_required_shots=0, review_required_shots=0)
        for shot in p["shots"]:
            shot["qc_status"] = "pass"
        self.assertEqual(timeline_evidence(snapshot)["video_completion"], "formal")
        snapshot["delivery"]["formal_exports"][0]["current_soundtrack"] = False
        snapshot["delivery"]["independent"][0]["current_soundtrack"] = False
        evidence = timeline_evidence(snapshot)
        self.assertEqual(evidence["video_completion"], "formal")
        self.assertIsNone(evidence["delivery"]["currentFormal"])
        self.assertIsNone(evidence["delivery"]["currentFinal"])
        self.assertEqual(evidence["delivery"]["currentVisualFormal"], 0)

    def test_comic_without_delivery_requires_verified_stills_and_no_unresolved_attempts(self):
        snapshot = finished("comic")
        snapshot["delivery"] = {"status": "none"}
        snapshot["shot_progress"].update(go_shots=3, postproduction_required_shots=0,
            review_required_shots=0, selected_shots=0, selection_status="not_recorded")
        self.assertEqual(timeline_evidence(snapshot)["video_completion"], "comic_go")
        snapshot["flow"]["visual"]["director_stills"]["shot_ids"] = [1, 2, 1]
        self.assertIsNone(timeline_evidence(snapshot)["video_completion"])

    def test_missing_or_out_of_range_progress_is_unknown(self):
        snapshot = finished()
        snapshot["shot_progress"]["go_shots"] = 4
        self.assertIsNone(timeline_evidence(snapshot)["progress"])
        self.assertIsNone(timeline_evidence({})["video_completion"])


    def test_http_snapshot_contains_authoritative_projection_for_both_project_kinds(self):
        import json
        import tempfile
        from pathlib import Path
        try:
            from fastapi.testclient import TestClient
            from ai_studio.web.app import create_app
        except ImportError:
            self.skipTest("optional workbench HTTP dependencies unavailable")
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder).resolve() / "projects"
            for kind in ("mv", "comic"):
                project = root / kind / "timeline-demo"
                project.mkdir(parents=True)
                (project / "project.json").write_text(json.dumps(
                    {"title": "Timeline demo", "shots": [{"shot_id": 1, "duration": 2}]}),
                    encoding="utf-8")
            with TestClient(create_app(root), base_url="http://127.0.0.1:8765", client=("127.0.0.1", 50000)) as client:
                for kind in ("mv", "comic"):
                    response = client.get("/api/project", params={"project": kind + "/timeline-demo"})
                    self.assertEqual(response.status_code, 200, response.text)
                    data = response.json()
                    self.assertEqual(data["kind"], kind)
                    proof = data["timeline_evidence"]
                    self.assertEqual(proof, timeline_evidence(data))
                    self.assertIsNone(proof["video_completion"])
                    self.assertIsNone(proof["progress"])
