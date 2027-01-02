"""Reading a workbench snapshot must never launch a production QC job."""
from contextlib import ExitStack
import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from ai_studio.cli import workbench_status
from ai_studio.core.production import pipeline, qc, video_adoption
from ai_studio.web.reads.delivery import progress_view
from ai_studio.web.reads.monitoring.next_actions import next_actions


class WebSamplingTests(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.root = Path(stack.enter_context(tempfile.TemporaryDirectory())).resolve()
        for module, name in ((qc, "_run"), (qc, "inspect_shot"), (pipeline, "_inspect"),
                             (video_adoption, "qc_toolchain"), (video_adoption, "adopted_videos")):
            stack.enter_context(patch.object(module, name, side_effect=AssertionError(name)))
        self.source, self.pid, self.take = "b" * 64, "a" * 64, "c" * 32
        self.row = {"type": "production", "shot_id": 1, "stage": "video", "plan_id": self.pid,
                    "path": "output/candidate.mp4", "sha256": "d" * 64, "attempt_id": self.take,
                    "status": "needs_human_qc", "route_id": "e"*64, "job_id":"job1", "adoption": {"source_plan_id": self.source}}
        self.shot = {"shot_id": 1, "media_type": "video", "attempt_id": self.take, "route_id":"e"*64,
                     "visual_review_route":{"route_id":"e"*64,"director_source":{"sha256":"e"*64},
                                            "timing":{"frames":96},"render_frames":96}}
        self.formal = {"status": "ready", "plan_id": self.pid, "approval_status": "approved", "shots": [self.shot]}
        self.record = {"shot_id": 1, "attempt_id": self.take, "plan_id": self.source,
                       "artifact": {"kind": "video", "path": self.row["path"], "sha256": self.row["sha256"]},
                       "visual_result": "pass", "actual_observation": "Original review", "dual_agent_visual": True,
                       "source_sha256":"e"*64,"generated_frames":96,"edit_frames":96,"job_id":"job1"}
        self.path = self.root / f"output/production/video_visual_qc/{self.source}/01-{self.take}.json"
        self.path.parent.mkdir(parents=True)

    def progress(self, *others, exports=()):
        return progress_view(self.root, self.formal, [self.row, *others], [self.shot],
                             {"phase": "video"}, {"formal_exports": exports})[0]

    def test_adopted_still_keeps_source_for_read_only_review(self):
        progress, jobs = progress_view(self.root, self.formal, [dict(self.row, stage="image")], [self.shot],
                                       {"phase":"stills"}, {"formal_exports":[]})
        self.assertEqual(progress["shots"][0]["source_plan_id"], self.source)
        for kind in ("mv", "comic"):
            snapshot = {"kind":kind, "production":self.formal, "shot_progress":progress, "native_jobs":jobs}
            self.assertEqual(workbench_status._role_briefs(snapshot, None),
                             {"qa":{"task":"review_stills","shot_ids":[1]}})

    def test_original_take_missing_changed_and_failed_record(self):
        self.assertEqual(self.progress()["shots"][0]["qc_status"], "missing")
        self.path.write_text(json.dumps(self.record), encoding="utf-8")
        self.row["qc_record_sha256"] = hashlib.sha256(self.path.read_bytes()).hexdigest()
        observed = self.progress()
        self.assertEqual(observed["go_shots"], 1)
        self.assertEqual(observed["shots"][0]["visual_notes"], "Original review")
        self.path.write_text(json.dumps(dict(self.record, visual_result="fail")), encoding="utf-8")
        self.assertEqual(self.progress()["shots"][0]["qc_status"], "mismatch")
        self.row.pop("qc_record_sha256")
        unpinned = self.progress()
        self.assertEqual(unpinned["shots"][0]["qc_status"], "mismatch")
        self.assertEqual(unpinned["needs_repair_shots"], 0)
        self.row.pop("adoption")
        self.row["plan_id"] = self.formal["plan_id"] = self.source
        self.assertEqual(self.progress()["needs_repair_shots"], 1)
        self.row["sha256"] = "f" * 64
        wrong = self.progress()
        self.assertEqual(wrong["shots"][0]["qc_status"], "mismatch")
        self.assertIsNone(wrong["shots"][0]["visual_notes"])
        self.assertEqual(wrong["go_shots"], 0)
        self.assertEqual(wrong["review_required_shots"], 1)

    def test_only_current_pinned_review_supplies_exit_state(self):
        self.row.pop("adoption")
        self.row["plan_id"] = self.formal["plan_id"] = self.source
        self.formal["evidence"] = {"facts":{"shots":[
            {"shot_id":1,"shot":{"production":{"drama":{"group":"room","exit":{"hand":"right"}}}}}]}}
        self.record.update(schema_version=2, basis="declared-actual-video-observations",
                           visual_notes="Right hand visible", independent_notes="Same grip at cut",
                           dual_agent_visual=True, observed_exit={"hand": "right"})
        self.path.write_bytes(pipeline._bytes(self.record))
        self.row["qc_record_sha256"] = hashlib.sha256(self.path.read_bytes()).hexdigest()
        self.assertEqual({"hand": "right"}, self.progress()["shots"][0]["observed_exit"])
        self.shot["attempt_id"] = "e" * 32
        self.assertNotIn("observed_exit", self.progress()["shots"][0])
        self.shot["attempt_id"] = self.take
        self.row["sha256"] = "f" * 64
        self.assertNotIn("observed_exit", self.progress()["shots"][0])

    def test_unpinned_carry_forward_cannot_promote_later_pass_record(self):
        self.row["qc_record_sha256"] = None
        self.row["qc_approval_notes"] = ["Approved original remark"]
        missing = self.progress()["shots"][0]
        self.assertEqual(missing["qc_status"], "missing")
        self.assertEqual(missing["visual_notes"], "Approved original remark")
        self.path.write_text(json.dumps(self.record), encoding="utf-8")
        observed = self.progress()
        self.assertEqual(observed["shots"][0]["qc_status"], "mismatch")
        self.assertEqual(observed["shots"][0]["visual_notes"], "Approved original remark")
        self.assertEqual(observed["go_shots"], 0)

    def test_older_pass_does_not_clear_new_take_and_export_chooses_exact_version(self):
        self.path.write_text(json.dumps(self.record), encoding="utf-8")
        self.row["qc_record_sha256"] = hashlib.sha256(self.path.read_bytes()).hexdigest()
        newer = dict(self.row, attempt_id="e" * 32, sha256="f" * 64)
        self.shot["attempt_id"] = newer["attempt_id"]
        progress = self.progress(newer)
        self.assertEqual(progress["go_shots"], 0)
        self.assertEqual(progress["review_required_shots"], 1)
        selected = {"shot_id": 1, "attempt_id": self.take, "source_plan_id": self.source,
                    "artifact_sha256": self.row["sha256"]}
        exports = [{"verified": True, "current_plan": True, "plan_id": self.pid, "selection": [selected],
                    "sha256": "f" * 64, "path": "output/formal.mp4"}]
        progress = self.progress(newer, exports=exports)
        self.assertEqual(progress["go_shots"], 1)
        self.assertEqual(progress["selected_shots"], 1)
        snapshot = {"kind": "mv", "shots": [self.shot], "production": self.formal, "shot_progress": progress,
                    "candidates": [self.row, newer],
                    "project": {"production": {"director": {"phase": "video"}}},
                    "delivery": {"status": "verified", "formal_exports": exports}}
        self.assertFalse({"qc_candidate", "director_select_final"}.intersection(
            item["action"] for item in next_actions(snapshot, self.root)))
