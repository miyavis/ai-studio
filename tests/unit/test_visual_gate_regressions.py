"""Visual GO projections must agree with the native proof, using exact receipts."""
import hashlib
import json
import unittest
from ai_studio.core.production import pipeline, visual_review
from tests.unit import test_web_qc_sampling as fixtures

class VisualGateRegression(unittest.TestCase):
    def test_exact_proof_and_projection(self):
        for mode in ("valid", "wrong_source", "noncanonical", "bad_exit", "handoff_conflict", "pending_post", "legacy_single", "legacy_dual", "bad_schema", "wrong_job", "wrong_route", "stale", "missing"):
            with self.subTest(mode=mode):
                t=fixtures.WebSamplingTests(); t.setUp()
                try:
                    t.row.pop("adoption"); t.row["plan_id"]=t.formal["plan_id"]=t.source
                    candidate={"attempt_id":t.take,"job_id":"job1","artifact":t.record["artifact"], "route_id":"e"*64}
                    route={"director_source":{"sha256":"e"*64},"render_frames":96,"timing":{"frames":96},"route_id":"e"*64}
                    row={"shot_id":1,"route":route,"shot":{"production":{"drama":{"group":"room","exit":{"lamp":"lit"}}}}}
                    rows=[row,{"shot_id":2,"shot":{"production":{"drama":{"group":"room"}}}},
                          {"shot_id":3,"shot":{"production":{"drama":{"group":"room","entry":{"lamp":"dark" if mode=="handoff_conflict" else "lit"}}}}}]
                    plan={"plan_id":t.source,"shots":rows}
                    t.formal["evidence"]={"facts":{"shots":rows}}
                    t.shot.update(route_id=route["route_id"],visual_review_route=route)
                    t.row.update(job_id=candidate["job_id"],route_id=route["route_id"])
                    record=visual_review._binding({"plan_id":t.source},row,candidate)
                    record.update(schema_version=2,basis="declared-actual-video-observations",visual_notes="first reviewer",independent_notes="second reviewer",dual_agent_visual=True,observed_exit={"lamp":"lit"},visual_result="pass")
                    if mode=="wrong_source": record["source_sha256"]="f"*64
                    if mode=="bad_exit": record["observed_exit"]={"lamp":123}
                    if mode=="pending_post": record["postproduction_required"]=True
                    if mode in ("legacy_single", "legacy_dual"):
                        record.update(schema_version=1, actual_observation="legacy combined observation")
                        for key in ("visual_notes", "independent_notes", "observed_exit"): record.pop(key)
                        if mode=="legacy_single": record.pop("dual_agent_visual")
                    if mode=="bad_schema": record["schema_version"]=True
                    if mode=="wrong_job": record["job_id"]="other job"
                    if mode=="wrong_route":
                        candidate["route_id"]=t.row["route_id"]="f"*64
                    raw=pipeline._bytes(record) if mode!="noncanonical" else json.dumps(record).encode()
                    t.path.write_bytes(raw); t.row["qc_record_sha256"]=hashlib.sha256(raw).hexdigest()
                    if mode=="stale": t.shot["attempt_id"]="e"*32
                    if mode=="missing": t.path.unlink()
                    progress=t.progress(); item=progress["shots"][0]
                    proof=visual_review.visual_go_proof(t.root,plan,row,candidate)
                    self.assertEqual(progress["go_shots"],int(mode in ("valid","legacy_dual")))
                    self.assertEqual("observed_exit" in item,mode=="valid")
                    if mode!="stale": self.assertEqual(proof is not None,mode in ("valid","legacy_dual"))
                    if mode=="pending_post": self.assertEqual(item["qc_status"],"postproduction_required")
                    if mode=="handoff_conflict": self.assertEqual(item["qc_status"],"needs_review")
                finally: t.doCleanups()

    def test_adopted_observed_exit_revalidated_in_both_frozen_plans(self):
        from copy import deepcopy
        from unittest.mock import patch
        from ai_studio.core.production import director_phase, video_adoption
        t=fixtures.WebSamplingTests(); t.setUp()
        try:
            route=t.shot["visual_review_route"]
            row={"shot_id":1,"route":route,"shot":{"production":{"drama":{"group":"room","exit":{"lamp":"lit"}}}}}
            rows=[row,{"shot_id":2,"shot":{"production":{"drama":{"group":"room"}}}},
                  {"shot_id":3,"shot":{"production":{"drama":{"group":"room","entry":{"lamp":"lit"}}}}}]
            candidate={"attempt_id":t.take,"job_id":"job1","artifact":t.record["artifact"]}
            record=visual_review._binding({"plan_id":t.source},row,candidate)
            record.update(schema_version=2,basis="declared-actual-video-observations",visual_notes="first",
                          independent_notes="second",dual_agent_visual=True,observed_exit={"lamp":"lit"},visual_result="pass")
            raw=pipeline._bytes(record)
            digest=hashlib.sha256(raw).hexdigest()
            t.path.write_bytes(raw)
            t.row["qc_record_sha256"]=digest
            review={"record_sha256":digest,"notes":["first"]}
            for conflict in ("none","source","target"):
                with self.subTest(conflict=conflict):
                    source,target=deepcopy(rows),deepcopy(rows)
                    if conflict!="none":
                        (source if conflict=="source" else target)[2]["shot"]["production"]["drama"]["entry"]["lamp"]="dark"
                    t.formal["evidence"]={"facts":{"shots":target}}
                    with patch.object(director_phase, "_approved_review", return_value={"shots":source}):
                        progress=t.progress()
                    self.assertEqual(progress["go_shots"],int(conflict=="none"))
                    self.assertEqual("observed_exit" in progress["shots"][0],conflict=="none")
                    evidence=object.__new__(video_adoption._VideoEvidence)
                    evidence.root=t.root
                    evidence.target={"shots":target}
                    evidence.plan=lambda pid:{"shots":source}
                    evidence.read=lambda rel, limit:raw
                    if conflict=="none":
                        evidence.visual_review(t.source,1,row,candidate,review)
                    else:
                        with self.assertRaises(pipeline.Blocked):
                            evidence.visual_review(t.source,1,row,candidate,review)
                        self.assertEqual(progress["shots"][0]["qc_status"],"needs_review")
        finally: t.doCleanups()

    def test_empty_approved_subtitle_is_valid_but_missing_is_not(self):
        from tempfile import TemporaryDirectory
        from pathlib import Path
        from ai_studio.core.postprocess.evidence import EXPORTS, verify_sidecars
        with TemporaryDirectory() as folder:
            root=Path(folder).resolve()
            eid="a"*64
            rel=f"{EXPORTS}/{eid}/subtitle.srt"
            subtitle=root/rel
            subtitle.parent.mkdir(parents=True)
            subtitle.write_bytes(b"")
            record={"sidecars":{"subtitle.srt":rel},"sidecar_sha256":{"subtitle.srt":hashlib.sha256(b"").hexdigest()}}
            verify_sidecars(root,eid,record)
            verify_sidecars(root,eid,{"sidecar_sha256":{},"sidecars":{}})
            subtitle.unlink()
            with self.assertRaises(OSError):
                verify_sidecars(root,eid,record)

    def test_final_action_requires_current_comic_visual_go(self):
        from ai_studio.web.reads.monitoring.next_actions import _director_steps
        pid="a"*64
        formal={"status":"ready","plan_id":pid,"approval_status":"approved","shots":[{"shot_id":1}]}
        snapshot={"kind":"comic","shots":[{"shot_id":1}],"production":formal,
                  "project":{"production":{"director":{"phase":"video","frames_id":pid}}},
                  "flow":{"visual":{"director_stills":{"verified":True,"frames_id":pid,
                          "still_plan_id":pid,"selected_count":1,"shot_ids":[1]}}},
                  "candidates":[{"shot_id":1,"type":"production","stage":"video",
                   "plan_id":pid,"status":"needs_human_qc","path":"clip.mp4"}],
                  "shot_progress":{"stage":"video","proof_status":"verified","plan_id":pid,"total":1,
                    "go_shots":0,"selected_shots":0,"candidate_shots":1,"inflight_shots":0,
                    "needs_repair_shots":0,"failed_shots":0,"review_required_shots":1,"pending_shots":0}}
        self.assertEqual(_director_steps(snapshot,"video",formal),[])
        snapshot["shot_progress"].update(go_shots=1,review_required_shots=0)
        self.assertEqual(_director_steps(snapshot,"video",formal)[0]["action"],"director_select_final")
