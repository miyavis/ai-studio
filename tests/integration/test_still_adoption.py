import hashlib
import json
from pathlib import Path
import unittest
from unittest.mock import patch

from tests.integration import test_director_011_delivery as fixtures
from tests.integration.test_director_011_delivery import dump
from ai_studio.core.production import pipeline, director_phase
from ai_studio.core.production.runner.native import Native


class StillAdoptionTests(unittest.TestCase):
    setUp = fixtures.DirectorEndToEnd.setUp
    cli = fixtures.DirectorEndToEnd.cli
    save = fixtures.DirectorEndToEnd.save
    shot = fixtures.DirectorEndToEnd.shot
    init = fixtures.DirectorEndToEnd.init
    plan_and_approve = fixtures.DirectorEndToEnd.plan_and_approve
    fake = fixtures.DirectorEndToEnd.fake

    def prepare(self):
        self.init("comic", {"title": "Adoption", "production": {"flow": {"scenes": [
            {"id": "s", "shot_ids": [1,2,3]}]}}, "shots": [self.shot(i) for i in (1,2,3)]})
        old = self.plan_and_approve()
        service = self.fake("workflows/production_zimage_t2i_api.json")
        with patch("ai_studio.core.production.routing.LocalVisualClient", return_value=service):
            receipts = {row["shot_id"]: self.cli("render", row["shot_id"], old["plan_id"])
                        for row in old["shots"]}
        project = json.loads(self.path.read_text(encoding="utf-8"))
        project["shots"][1]["keyframe_t2i_prompt"] += ". The corrected background has a glass door."
        self.save(project)
        new = self.plan_and_approve()
        self.assertNotEqual(old["plan_id"], new["plan_id"])
        self.assertEqual(old["shots"][0], new["shots"][0])
        self.assertEqual(old["shots"][2], new["shots"][2])
        self.assertNotEqual(old["shots"][1], new["shots"][1])
        return old, new, receipts, service

    def binding(self, old, receipts, *ids):
        return {str(sid): {"plan_id": old["plan_id"], "attempt_id": receipts[sid]["attempt_id"]}
                for sid in ids}

    def test_directional_edit_reuses_only_explicit_unchanged_stills_and_advances(self):
        old,new,receipts,service=self.prepare(); pid=new["plan_id"]
        unchanged=self.binding(old,receipts,1,3)
        old_attempt_dir=self.root/"output/production/attempts"/old["plan_id"]
        old_bytes={file.relative_to(old_attempt_dir):file.read_bytes()
                   for file in old_attempt_dir.rglob("*.json")}
        self.cli("adopt-stills",pid,"--selection",dump(self.binding(old,receipts,1,2)),success=False)
        self.assertFalse((self.root/"output/production/adoptions"/pid).exists())
        adoption=self.cli("adopt-stills",pid,"--selection",dump(unchanged))
        self.assertEqual(adoption["adopted_count"],2)
        self.assertEqual(old_bytes,{file.relative_to(old_attempt_dir):file.read_bytes()
                                  for file in old_attempt_dir.rglob("*.json")})
        self.assertEqual(len(service.jobs),3)
        flow=self.cli('status',success=False)
        self.assertEqual(flow['visual']['candidate_count'],2)
        self.assertEqual({row['shot_id'] for row in flow['visual']['shots'] if row.get('adoption')},{1,3})
        self.assertFalse(pipeline._receipts(self.root,pid,1))
        from ai_studio.web.reads.model import project_snapshot
        view=project_snapshot(self.root)
        shown=[row for row in view['candidates'] if row.get('type')=='production'
               and row.get('plan_id')==pid and row.get('adoption')]
        self.assertEqual({row['shot_id'] for row in shown},{1,3})
        self.assertTrue(all(row['adoption']['source_plan_id']==old['plan_id'] and
                            row['status']=='needs_human_qc' for row in shown))
        # Current QC knows the real source; native sees the first missing shot only.
        qc=self.cli("qc","--shot",1,"--attempt",receipts[1]["attempt_id"],success=False)
        self.assertEqual(qc["results"][0]["attempt_id"],receipts[1]["attempt_id"])
        self.assertEqual(qc['results'][0]['metrics']['objective_status'],'pass')
        from ai_studio.core.production.runner.native import Native
        step,status=Native().observe(self.root,{"kind":"comic","output":{"destination":"output/fixture.mp4"}},[],None)
        self.assertEqual(step.action,"render_shot",status)
        self.assertEqual(step.binding["shot_id"],2)
        with patch("ai_studio.core.production.routing.LocalVisualClient", return_value=service):
            self.cli("render",1,pid,success=False)
            replacement=self.cli("render",2,pid)
        self.assertEqual(len(service.jobs),4)
        selected={"1":receipts[1]["attempt_id"],"2":replacement["attempt_id"],"3":receipts[3]["attempt_id"]}
        self.cli("advance",pid,"--selection",dump(selected))
        video=self.cli("plan")
        self.assertEqual(video["director_phase"],"video")
        self.assertEqual(video["shots"][0]["route"]["director_source"]["sha256"],
                         receipts[1]["artifact"]["sha256"])
        self.assertEqual(video["shots"][1]["route"]["director_source"]["sha256"],
                         replacement["artifact"]["sha256"])
        self.assertEqual(len(service.jobs),4)
        self.assertFalse((self.root/"output/production/attempts"/video["plan_id"]).exists())

    def test_tampered_source_receipt_or_candidate_cannot_be_adopted(self):
        old,new,receipts,_=self.prepare(); pid=new["plan_id"]
        path=self.root/receipts[1]["artifact"]["path"]
        path.write_bytes(b"tampered")
        self.cli("adopt-stills",pid,"--selection",dump(self.binding(old,receipts,1)),success=False)
        self.assertFalse((self.root/"output/production/adoptions"/pid).exists())


    def test_both_frozen_approvals_rechecked_and_manifest_is_not_a_selection(self):
        old,new,receipts,service=self.prepare(); pid=new["plan_id"]
        review=self.root/"output/production/reviews"
        for plan_id in (old["plan_id"],pid):
            path=review/plan_id/"approval.json"; raw=path.read_bytes()
            path.unlink()
            self.cli("adopt-stills",pid,"--selection",dump(self.binding(old,receipts,1,3)),success=False)
            path.write_bytes(raw)
        selected=self.binding(old,receipts,1,3)
        first=self.cli("adopt-stills",pid,"--selection",dump(selected))
        again=self.cli("adopt-stills",pid,"--selection",dump(selected))
        self.assertEqual(first,again)
        self.assertEqual(json.loads(self.path.read_text(encoding="utf-8"))["production"]["director"]["phase"],"stills")
        self.assertFalse((self.root/"output/production/director/frames").exists())
        source=review/old["plan_id"]/"approval.json"; source.unlink()
        out=self.cli("qc","--shot",1,"--attempt",receipts[1]["attempt_id"],success=False)
        self.assertEqual(out["status"],"blocked")

    def test_unresolved_historical_job_blocks_adoption(self):
        from ai_studio.core.asset_tasks.ledger import storage
        old,new,receipts,_=self.prepare(); pid=new["plan_id"]
        # A pre-durable legacy attempted POST with no job proof stays unconfirmed.
        aid="b"*32
        start={"schema_version":1,"plan_id":old["plan_id"],"shot_id":1,"attempt_id":aid,
               "route_id":old["shots"][0]["route"]["route_id"],"started_ns":123,"status":"pending"}
        storage.publish(self.root.resolve(),
                        f"output/production/attempts/{old['plan_id']}/1/{aid}/started.json",
                        storage.encoded(start))
        rejected=self.cli("adopt-stills",pid,"--selection",dump(self.binding(old,receipts,1)),success=False)
        self.assertIn("unresolved",rejected["error"])
        self.assertFalse((self.root/"output/production/adoptions"/pid).exists())

    def test_dispatch_and_adoption_tamper_block_later_video_phase(self):
        old,new,receipts,service=self.prepare(); pid=new["plan_id"]
        self.cli("adopt-stills",pid,"--selection",dump(self.binding(old,receipts,1,3)))
        with patch("ai_studio.core.production.routing.LocalVisualClient", return_value=service):
            replacement=self.cli("render",2,pid)
        selected={"1":receipts[1]["attempt_id"],"2":replacement["attempt_id"],"3":receipts[3]["attempt_id"]}
        self.cli("advance",pid,"--selection",dump(selected))
        self.assertEqual(self.cli("plan")["director_phase"],"video")
        path=(self.root/"output/production/attempts"/old["plan_id"]/"1"/receipts[1]["attempt_id"]
              /"dispatch.json")
        raw=path.read_bytes()
        path.write_bytes(b'{}')
        self.cli("plan",success=False)
        path.write_bytes(raw)
        manifest=self.root/"output/production/adoptions"/pid/"manifest.json"
        data=json.loads(manifest.read_bytes()); data["entries"][0]["artifact"]["sha256"]="f"*64
        from ai_studio.core.asset_tasks.ledger import storage
        body={k:v for k,v in data.items() if k!="adoption_id"}
        data["adoption_id"]=storage.sha(storage.encoded(body))
        manifest.write_bytes(storage.encoded(data))
        self.cli("plan",success=False)
        self.assertEqual(len(service.jobs),4)

    def test_native_snapshot_rechecks_adopted_sources_and_uses_two_context_builds(self):
        from ai_studio.core.asset_tasks.ledger import storage
        old,new,receipts,service=self.prepare(); pid=new["plan_id"]
        self.cli("adopt-stills",pid,"--selection",dump(self.binding(old,receipts,1,3)))
        spec={"kind":"comic","output":{"destination":"output/fixture.mp4"}}
        def observe(): return Native().observe(self.root,spec,[],None)
        with patch.object(pipeline,"_context",wraps=pipeline._context) as calls, patch.object(pipeline,"_inspect",wraps=pipeline._inspect) as qc:
            step,status=observe()
        self.assertEqual(step.action,"render_shot",status)
        self.assertEqual(step.binding["shot_id"],2)
        self.assertEqual(calls.call_count,2)
        self.assertEqual(qc.call_count,1)
        # All changes happen after the first adopted still passed QC, while the
        # next action is still only an observation. It must not escape the guard.
        prefix=self.root/"output/production/attempts"/old["plan_id"]/"1"/receipts[1]["attempt_id"]
        paths=[self.root/"output/production/reviews"/old["plan_id"]/"approval.json",
               prefix/"dispatch.json", self.root/receipts[1]["artifact"]["path"],
               self.root/"output/production/adoptions"/pid/"manifest.json"]
        real=pipeline._inspect
        def mutate_during_qc(mutate):
            def inspect(*args,**kwargs):
                result=real(*args,**kwargs)
                mutate()
                return result
            with patch.object(pipeline,"_inspect",side_effect=inspect):
                step,status=observe()
            self.assertIsNone(step,status)
            self.assertEqual(status["status"],"blocked")
        for path in paths:
            original=path.read_bytes()
            try:
                mutate_during_qc(lambda: path.write_bytes(b"{}"))
            finally:
                path.write_bytes(original)
        aid="e"*32
        start={"schema_version":1,"plan_id":old["plan_id"],"shot_id":1,"attempt_id":aid,
               "route_id":old["shots"][0]["route"]["route_id"],"started_ns":123,"status":"pending"}
        pending=f"output/production/attempts/{old['plan_id']}/1/{aid}/started.json"
        try:
            mutate_during_qc(lambda: storage.publish(self.root.resolve(),pending,storage.encoded(start)))
        finally:
            evidence=self.root/pending
            evidence.unlink(missing_ok=True)
            if evidence.parent.exists(): evidence.parent.rmdir()
        def reject_qc(*args,**kwargs):
            result=real(*args,**kwargs)
            result["metrics"]["objective_status"]="failed"
            return result
        with patch.object(pipeline,"_inspect",side_effect=reject_qc):
            step,status=observe()
        self.assertIsNone(step,status)
        self.assertEqual(status["status"],"blocked")
        self.assertIn("objective QC",status["reason"])
        self.assertEqual(observe()[0].binding["shot_id"],2)
        self.assertEqual(len(service.jobs),3)

    def test_adopted_frame_video_dispatch_and_recover(self):
        from ai_studio.core.production.shot_recovery import recover_shot
        old,new,receipts,service=self.prepare(); pid=new["plan_id"]
        self.cli("adopt-stills",pid,"--selection",dump(self.binding(old,receipts,1,3)))
        with patch("ai_studio.core.production.routing.LocalVisualClient", return_value=service):
            replacement=self.cli("render",2,pid)
        selected={"1":receipts[1]["attempt_id"],"2":replacement["attempt_id"],"3":receipts[3]["attempt_id"]}
        self.cli("advance",pid,"--selection",dump(selected))
        video=self.plan_and_approve(); vpid=video["plan_id"]
        self.assertEqual(video["shots"][0]["route"]["director_source"]["sha256"],receipts[1]["artifact"]["sha256"])
        source=self.root/receipts[1]["artifact"]["path"]
        source_bytes=source.read_bytes()
        movie=fixtures.DirectorEndToEnd.old_video_fixture(self,video["shots"][0]["route"]["render_frames"])
        api=self.fake("workflows/production_director_i2v_api.json",movie=movie.read_bytes())
        original_wait=api.wait
        def submitted(_): raise TimeoutError("original accepted job waiting")
        api.wait=submitted;api.lookup=original_wait
        attempt=pipeline.render_shot(self.root,1,vpid,client=api)
        self.assertEqual(attempt["status"],"submitted",attempt)
        self.assertEqual(len(api.jobs),1)
        self.assertEqual(api.uploaded,[source_bytes])
        # Approved frozen frames remain readable while the legitimate VIDEO job is active.
        self.assertEqual(pipeline.plan_project(self.root),video)
        again=pipeline.render_shot(self.root,1,vpid,client=api)
        self.assertEqual(again["attempt_id"],attempt["attempt_id"])
        self.assertEqual(len(api.jobs),1)
        done=recover_shot(self.root,1,attempt["attempt_id"],vpid,client=api)
        self.assertEqual(done["status"],"rendered",done)
        self.assertEqual(source.read_bytes(),source_bytes)
        # Frozen source still approvals, native receipts, and artifact content
        # must remain strict after transitioning to real video workflow.
        for path in (self.root/"output/production/reviews"/old["plan_id"]/"approval.json",
                     self.root/"output/production/attempts"/old["plan_id"]/"1"/receipts[1]["attempt_id"]/"started.json",
                     source):
            original=path.read_bytes()
            try:
                path.unlink()
                with self.assertRaises((pipeline.Blocked,ValueError,OSError)):
                    pipeline.plan_project(self.root)
            finally: path.write_bytes(original)
        self.assertEqual(pipeline.plan_project(self.root),video)
        # A malformed unrelated historical empty attempt is NOT skipped by
        # render's real history check, even though frame source verification is narrower.
        empty=self.root/"output/production/attempts"/("e"*64)/"3"/("a"*32)
        empty.mkdir(parents=True)
        from ai_studio.core.production.still_adoption import adopted_stills
        with self.assertRaises(pipeline.Blocked):
            adopted_stills(self.root,new)
        with self.assertRaises(pipeline.Blocked):
            pipeline.render_shot(self.root,3,vpid,client=api)
        self.assertEqual(len(api.jobs),1)
