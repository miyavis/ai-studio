"""Carry an explicitly approved original Pika candidate, never a synthetic receipt."""
import json
from unittest.mock import patch
from tests.integration import test_video_only_revision as revision
import unittest
from tests.integration import test_director_011_delivery as fixtures
from ai_studio.core.production import pipeline, director_phase
from ai_studio.core.comfy.runner import video_dialogue as packet


class VideoAdoption(unittest.TestCase):
    approve_visuals=fixtures.DirectorEndToEnd.approve_visuals
    setUp=revision.VideoOnlyRevision.setUp
    cli=revision.VideoOnlyRevision.cli
    save=revision.VideoOnlyRevision.save
    shot=revision.VideoOnlyRevision.shot
    init=revision.VideoOnlyRevision.init
    fake=revision.VideoOnlyRevision.fake
    plan_and_approve=revision.VideoOnlyRevision.plan_and_approve
    render_stills_then_advance=revision.VideoOnlyRevision.render_stills_then_advance
    prepare=revision.VideoOnlyRevision.prepare
    old_video_fixture=fixtures.DirectorEndToEnd.old_video_fixture

    def original(self, *, recover=False):
        old,doc=self.prepare(); pid=old["plan_id"]
        movie=self.old_video_fixture(old["shots"][0]["route"]["render_frames"])
        service=fixtures.FakeComfy(json.loads(packet._LANDSCAPE.read_bytes()),self.png.getvalue(),movie.read_bytes())
        target=self.root/"comfy-input";target.mkdir()
        with patch("ai_studio.core.comfy.client.input_dir",return_value=target), patch("ai_studio.core.comfy.client.endpoint",return_value="http://127.0.0.1:8188"):
            if recover:
                from ai_studio.core.production.shot_recovery import recover_shot
                original_wait=service.wait
                with patch.object(service,"wait",side_effect=TimeoutError("accepted original job")):
                    pending=pipeline.render_shot(self.root,1,pid,client=service)
                self.assertEqual(pending["status"],"submitted",pending)
                self.assertEqual(len(service.jobs),1)
                service.lookup=original_wait
                receipt=recover_shot(self.root,1,pending["attempt_id"],pid,client=service)
            else:
                receipt=pipeline.render_shot(self.root,1,pid,client=service)
        self.assertEqual(receipt["status"],"rendered",receipt)
        prefix=self.root/f"output/production/attempts/{pid}/1/{receipt['attempt_id']}"
        from ai_studio.core.production import durable
        _,accepted=durable.read_dispatch(self.root,prefix.relative_to(self.root).as_posix(),json.loads((prefix/"started.json").read_bytes()))
        pin={"plan_id":pid,"attempt_id":receipt["attempt_id"],"graph_sha256":accepted["graph_sha256"],
             "seed":service.jobs[0]["12"]["inputs"]["seed"], "artifact_sha256":receipt["artifact"]["sha256"],
             "result_sha256":fixtures.bytes_sha(prefix/"result.json"),
             "review":{"conclusion":"go","basis":"new-explicit-review","notes":["fixture reviewer A GO","fixture reviewer B GO"]}}
        doc["production"]["director"].update(video_carry_forward={"1":pin},video_overrides={"2":{"seed":5674}})
        self.save(doc);new=self.plan_and_approve()
        return old,new,receipt,pin,service,target,prefix

    def test_adopt_original_and_render_only_revised_shot(self):
        old,new,receipt,pin,service,target,prefix=self.original()
        self.assertEqual(old["shots"][0],new["shots"][0]); self.assertEqual(old["director_storyboard"],new["director_storyboard"])
        result=self.cli("adopt-videos",new["plan_id"],"--selection",fixtures.dump({"1":pin}))
        self.assertEqual(result["adopted_count"],1)
        from ai_studio.web.reads.model import project_snapshot
        def observe():
            with patch("subprocess.Popen", side_effect=AssertionError("viewer spawned a process")):
                return project_snapshot(self.root)
        snap = observe()
        adopted = next(c for c in snap["candidates"] if c.get("adoption") and c.get("stage") == "video")
        self.assertEqual((adopted["plan_id"], adopted["attempt_id"]), (new["plan_id"], receipt["attempt_id"]))
        self.assertIsNone(adopted["qc_record_sha256"])
        self.assertEqual(adopted["qc_approval_notes"], pin["review"]["notes"])
        notes = "\n".join(pin["review"]["notes"])
        self.assertEqual(snap["shot_progress"]["go_shots"], 1)
        self.assertEqual(snap["shot_progress"]["shots"][0]["qc_status"], "pass")
        self.assertEqual(snap["shot_progress"]["shots"][0]["visual_notes"], notes)
        # A later QC document was never part of this explicitly reviewed pin.
        late = self.root/f"output/production/video_visual_qc/{old['plan_id']}/01-{receipt['attempt_id']}.json"
        late.parent.mkdir(parents=True, exist_ok=True)
        late.write_text(fixtures.dump({"plan_id":old["plan_id"], "shot_id":1,
                        "attempt_id":receipt["attempt_id"], "artifact":receipt["artifact"],
                        "visual_result":"pass", "visual_notes":"not in the original pin"}), encoding="utf8")
        try:
            current = observe()["shot_progress"]
            self.assertEqual(current["go_shots"], 0)
            self.assertEqual(current["shots"][0]["qc_status"], "mismatch")
            self.assertEqual(current["shots"][0]["visual_notes"], notes)
        finally:
            late.unlink()
        from ai_studio.core.production.runner.native import Native
        step,status=Native().observe(self.root,{"kind":"comic","output":{"destination":"output/fixture.mp4"}},[],None)
        self.assertEqual(step.action,"render_shot",status)
        self.assertEqual(step.binding["shot_id"],2)
        q=pipeline.inspect_project(self.root,1)
        self.assertEqual(q["results"][0]["attempt_id"],receipt["attempt_id"])
        self.assertEqual(q["results"][0]["adoption"]["source_plan_id"],old["plan_id"])
        with self.assertRaises((ValueError,RuntimeError,OSError)):
            pipeline.render_shot(self.root,1,new["plan_id"],client=service)
        self.assertEqual(len(service.jobs),1)
        with patch("ai_studio.core.comfy.client.input_dir",return_value=target),patch("ai_studio.core.comfy.client.endpoint",return_value="http://127.0.0.1:8188"):
            fresh=pipeline.render_shot(self.root,2,new["plan_id"],client=service)
        self.assertEqual(fresh["status"],"rendered",fresh);self.assertEqual(len(service.jobs),2)
        selection={"1":receipt["attempt_id"],"2":fresh["attempt_id"]}
        _, project,plan=pipeline._context(self.root)
        picks=director_phase.selected_attempts(self.root,project,plan,selection,"video",{})
        self.assertEqual(picks[0]["artifact"],receipt["artifact"]);self.assertIn("adoption",picks[0])
        self.assertEqual((self.root/f"output/production/attempts/{new['plan_id']}/1").exists(),False)
        self.approve_visuals(new,{"2":fresh["attempt_id"]})
        delivered=self.cli("compose",new["plan_id"],"--selection",fixtures.dump(selection),"--destination","output/adopted-composed.mp4")
        self.assertEqual(delivered["frames"],192)
        self.assertEqual(fixtures.bytes_sha(self.root/delivered["destination"]),delivered["sha256"])
        (prefix/"submitted.json").unlink()
        with self.assertRaises((ValueError,RuntimeError,OSError)):
            director_phase.selected_attempts(self.root,project,plan,selection,"video",{})


    def test_pinned_and_legacy_video_qc_toolchain(self):
        from ai_studio.core.production.video_adoption import adopted_videos, _path
        from ai_studio.core.production import qc
        from ai_studio.core.asset_tasks.ledger import storage
        old,new,receipt,pin,service,target,prefix=self.original()
        pid=new["plan_id"]
        result=self.cli("adopt-videos",pid,"--selection",fixtures.dump({"1":pin}))
        entry=result["entries"][0]
        self.assertEqual(entry["qc_toolchain"],qc.qc_toolchain_pin(qc.qc_toolchain()))
        _,project,plan=pipeline._context(self.root)
        self.assertEqual(adopted_videos(self.root,project,plan)[1]["attempt_id"],receipt["attempt_id"])
        # Even if the QC pixels would match, a different executable is not a
        # reproducible new pinned entry.
        with patch("ai_studio.core.production.video_adoption.qc_toolchain_pin",return_value={"ffmpeg_sha256":"0"*64,"ffprobe_sha256":"1"*64}):
            with self.assertRaisesRegex(ValueError,"toolchain differs"):
                adopted_videos(self.root,project,plan)
        manifest=self.root/_path(pid)
        legacy={k:v for k,v in result.items() if k in ("schema_version","target_plan_id","entries")}
        legacy["entries"]=[{k:v for k,v in entry.items() if k!="qc_toolchain"}]
        legacy["adoption_id"]=pipeline._sha(pipeline._bytes(legacy))
        manifest.write_bytes(pipeline._bytes(legacy)) # construct historical fixture, not production migration
        original_bytes=manifest.read_bytes()
        self.assertEqual(adopted_videos(self.root,project,plan)[1]["attempt_id"],receipt["attempt_id"])
        self.assertEqual(manifest.read_bytes(),original_bytes)
        inspect=pipeline._inspect
        def changed(*args,**kwargs):
            report=inspect(*args,**kwargs)
            report["artifacts"][0]["luma_first_sample"] += 0.01
            return report
        with patch.object(pipeline,"_inspect",side_effect=changed):
            with self.assertRaisesRegex(ValueError,"reproduce its exact evidence"):
                adopted_videos(self.root,project,plan)
        self.assertEqual(manifest.read_bytes(),original_bytes)

    def test_admission_and_immutable_proof_fail_closed(self):
        from ai_studio.core.production.video_adoption import adopted_videos
        import os
        old,new,receipt,pin,service,target,prefix=self.original()
        pid=new["plan_id"]
        binding=fixtures.dump({"1":pin})
        wrong={**pin,"seed":pin["seed"]+1}
        self.cli("adopt-videos",pid,"--selection",fixtures.dump({"1":wrong}),success=False)
        source_ap=self.root/"output/production/reviews"/old["plan_id"]/"approval.json"
        new_ap=self.root/"output/production/reviews"/pid/"approval.json"
        packet_dir=self.root/"output/dialogue_takes/001"
        bundle=next(folder for folder in packet_dir.iterdir() if folder.is_dir())
        stage=next((bundle/"staging").glob("*.graph_api.json"))
        stamp=stage.with_name(stage.name.replace(".graph_api.json",".json"))
        artifact=self.root/receipt["artifact"]["path"]
        for path in (source_ap,new_ap,bundle/"manifest.json",bundle/"graph_api.json",stage,stamp,
                     prefix/"dispatch.json",prefix/"submitted.json",prefix/"result.json",artifact):
            with self.subTest(path=path.name):
                data=path.read_bytes();path.write_bytes(data[:-1]+bytes([data[-1]^1]))
                try: self.cli("adopt-videos",pid,"--selection",binding,success=False)
                finally: path.write_bytes(data)
        alias=self.root/"hardlink.mp4";os.link(artifact,alias)
        try: self.cli("adopt-videos",pid,"--selection",binding,success=False)
        finally: alias.unlink()
        result=self.cli("adopt-videos",pid,"--selection",binding)
        _,proj,plan=pipeline._context(self.root)
        self.assertEqual(adopted_videos(self.root,proj,plan)[1]["attempt_id"],receipt["attempt_id"])
        manifest=self.root/f"output/production/adoptions/{pid}/manifest.json"
        raw=manifest.read_bytes();data=json.loads(raw);data["entries"][0]["qc_sha256"]="0"*64
        data["adoption_id"]=pipeline._sha(pipeline._bytes({k:v for k,v in data.items() if k!="adoption_id"}))
        manifest.write_bytes(pipeline._bytes(data))
        with self.assertRaises((ValueError,RuntimeError,OSError)): adopted_videos(self.root,proj,plan)
        manifest.write_bytes(raw)
        self.assertEqual(result["entries"][0]["pin"],pin)

    def test_wrong_approved_pins_and_no_go_cannot_enter_adoption(self):
        old,new,receipt,pin,service,target,prefix=self.original()
        doc=json.loads(self.path.read_bytes()); direct=doc["production"]["director"]
        for key,wrong in [("seed",pin["seed"]+1),("graph_sha256","f"*64),("artifact_sha256","0"*64),
                          ("result_sha256","1"*64),("attempt_id","2"*32)]:
            with self.subTest(key=key):
                direct["video_carry_forward"]["1"]={**pin,key:wrong};self.save(doc)
                revised=self.plan_and_approve()
                self.cli("adopt-videos",revised["plan_id"],"--selection",fixtures.dump(direct["video_carry_forward"]),success=False)
        for bad in ({"conclusion":"no-go","notes":["bad","bad"]},{"conclusion":"go","notes":["only one"]}):
            direct["video_carry_forward"]["1"]={**pin,"review":bad};self.save(doc);self.cli("plan",success=False)

    def test_mutation_during_composition_blocks_final_destination(self):
        old,new,receipt,pin,service,target,prefix=self.original()
        self.cli("adopt-videos",new["plan_id"],"--selection",fixtures.dump({"1":pin}))
        with patch("ai_studio.core.comfy.client.input_dir",return_value=target),patch("ai_studio.core.comfy.client.endpoint",return_value="http://127.0.0.1:8188"):
            fresh=pipeline.render_shot(self.root,2,new["plan_id"],client=service)
        self.assertEqual(fresh["status"],"rendered",fresh)
        from ai_studio.core.production import director_compose
        original=director_compose._normalize
        once=True
        def mutate(*args,**kwargs):
            nonlocal once
            value=original(*args,**kwargs)
            if once:
                once=False
                (self.root/"output/production/reviews"/old["plan_id"]/"approval.json").unlink()
            return value
        selection={"1":receipt["attempt_id"],"2":fresh["attempt_id"]}
        with patch.object(director_compose,"_normalize",side_effect=mutate):
            self.cli("compose",new["plan_id"],"--selection",fixtures.dump(selection),"--destination","output/blocked.mp4",success=False)
        self.assertFalse((self.root/"output/blocked.mp4").exists())


    def test_existing_visual_qc_record_must_be_exact_go_not_manual_override(self):
        old,new,receipt,pin,service,target,prefix=self.original()
        doc=json.loads(self.path.read_bytes());direct=doc["production"]["director"]
        row=old["shots"][0];path=self.root/f"output/production/video_visual_qc/{old['plan_id']}/01-{receipt['attempt_id']}.json"
        path.parent.mkdir(parents=True)
        record={"plan_id":old["plan_id"],"shot_id":1,"attempt_id":receipt["attempt_id"],"job_id":receipt["job_id"],
                "artifact":receipt["artifact"],"source_sha256":row["route"]["director_source"]["sha256"],
                "generated_frames":row["route"]["render_frames"],"edit_frames":row["route"]["timing"]["frames"],
                "visual_result":"fail","dual_agent_visual":True,"visual_notes":"known NO-GO"}
        path.write_text(fixtures.dump(record),encoding="utf8")
        self.cli("adopt-videos",new["plan_id"],"--selection",fixtures.dump({"1":pin}),success=False)
        def approved_record():
            pin["review"]={"conclusion":"go","notes":[record["visual_notes"]],"record_sha256":fixtures.bytes_sha(path)}
            direct["video_carry_forward"]={"1":pin};self.save(doc);return self.plan_and_approve()["plan_id"]
        bad=approved_record();self.cli("adopt-videos",bad,"--selection",fixtures.dump({"1":pin}),success=False)
        record.update(visual_result="pass",visual_notes="actual two-reviewer GO")
        path.write_text(fixtures.dump(record),encoding="utf8")
        good=approved_record();self.cli("adopt-videos",good,"--selection",fixtures.dump({"1":pin}))
        from ai_studio.core.production.video_adoption import adopted_videos
        _,project,plan=pipeline._context(self.root)
        self.assertIn(1,adopted_videos(self.root,project,plan))
        from ai_studio.web.reads.model import project_snapshot
        def observe():
            with patch.object(pipeline, "_inspect", side_effect=AssertionError("viewer ran production QC")), \
                 patch("ai_studio.core.production.video_adoption.qc_toolchain", side_effect=AssertionError("QC tool lookup")), \
                 patch("subprocess.Popen", side_effect=AssertionError("viewer spawned a process")):
                return project_snapshot(self.root)["shot_progress"]
        observed = observe()
        self.assertEqual(observed["go_shots"], 1, observed)
        self.assertEqual(observed["shots"][0]["source_plan_id"], old["plan_id"])
        self.assertEqual(observed["shots"][0]["visual_notes"], "actual two-reviewer GO")
        path.write_text(fixtures.dump({**record, "visual_notes": "changed"}), encoding="utf8")
        self.assertEqual(observe()["shots"][0]["qc_status"], "mismatch")
        path.unlink()
        self.assertEqual(observe()["shots"][0]["qc_status"], "missing")
        with self.assertRaises((ValueError,RuntimeError,OSError)): adopted_videos(self.root,project,plan)


    def test_accepted_timeout_original_job_recovered_and_adopted(self):
        from ai_studio.core.production import durable
        from ai_studio.core.asset_tasks.ledger import storage
        old,new,receipt,pin,service,target,prefix=self.original(recover=True)
        _,accepted=durable.read_dispatch(self.root,prefix.relative_to(self.root).as_posix(),json.loads((prefix/"started.json").read_bytes()))
        self.assertNotEqual(accepted["output_prefix"],"production_"+receipt["render_id"])
        self.assertEqual(receipt["render_id"],storage.sha(storage.encoded({"recover":receipt["attempt_id"],"prefix":accepted["output_prefix"]}))[:32])
        self.cli("adopt-videos",new["plan_id"],"--selection",fixtures.dump({"1":pin}))
        self.assertEqual(len(service.jobs),1)
        q=pipeline.inspect_project(self.root,1)
        self.assertEqual(q["results"][0]["attempt_id"],receipt["attempt_id"])
        # Arbitrary render ID cannot masquerade as either original or recovery,
        # even when the wrapper checksum is recomputed.
        result=prefix/"result.json"; data=json.loads(result.read_bytes())
        data["receipt"]["render_id"]="f"*32
        data["sha256"]=pipeline._sha(pipeline._bytes(data["receipt"]))
        result.write_bytes(pipeline._bytes(data))
        with self.assertRaises((ValueError,RuntimeError,OSError)): pipeline.inspect_project(self.root,1)


    def test_conflicting_current_carry_attempt_cannot_recover_or_publish(self):
        from ai_studio.core.production import durable
        from ai_studio.core.asset_tasks.ledger import storage
        from ai_studio.core.production.shot_recovery import recover_shot
        import time
        old,new,receipt,pin,service,target,prefix=self.original()
        aid="e"*32;new_prefix=f"output/production/attempts/{new['plan_id']}/1/{aid}"
        start={"schema_version":1,"plan_id":new["plan_id"],"shot_id":1,"attempt_id":aid,
               "route_id":new["shots"][0]["route"]["route_id"],"started_ns":time.time_ns(),"status":"pending","submission_protocol":1}
        storage.publish(self.root,new_prefix+"/started.json",pipeline._bytes(start))
        _,accepted=durable.read_dispatch(self.root,prefix.relative_to(self.root).as_posix(),json.loads((prefix/"started.json").read_bytes()))
        copied={**accepted,"start_sha256":storage.sha(storage.encoded(start))}
        durable._write(self.root,new_prefix,"dispatch",{key:value for key,value in copied.items() if key!="job_id"})
        durable._write(self.root,new_prefix,"submitted",copied)
        self.assertEqual(pipeline._receipts(self.root,new["plan_id"],1)[0]["status"],"submitted")
        with self.assertRaisesRegex((ValueError,RuntimeError),"carried video requires its original adoption"):
            recover_shot(self.root,1,aid,new["plan_id"],client=service)
        self.assertFalse((self.root/new_prefix/"result.json").exists())
        self.assertEqual(len(service.jobs),1)
