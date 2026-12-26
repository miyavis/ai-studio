"""Synthetic local TTS history, durable POST fencing, and immutable audio."""
import json
import subprocess
import unittest
from unittest import mock

from ai_studio.core.media.utils import ffmpeg_bin, ffprobe_bin
from ai_studio.core.project import director_voice as voice, director_voice_jobs as jobs
from tests.integration import test_director_voice as fixture


class VoiceJobTests(unittest.TestCase):
    setUp = fixture.VoiceTests.setUp
    config = fixture.VoiceTests.config
    prepared = fixture.VoiceTests.prepared
    def prepare_job(self, nonce="0"*32):
        plan = voice.plan(self.root, 1, self.model, "design", attempt_nonce=nonce)
        rec = voice.prepare(self.root, 1, self.model, "design", attempt_nonce=nonce,
                            project_revision=self.revision, plan_id=plan["plan_id"],
                            confirm_authorized=True, api=self.api)
        graph = json.loads((self.root / rec["graph_path"]).read_bytes())
        return rec, graph

    def history(self, rec, graph, prompt="p1"):
        return {"prompt":[1,prompt,graph], "status":{"completed":True,"status_str":"success"},
                "outputs":{"90":{"audio":[{"type":"output","subfolder":"",
                    "filename":rec["output_prefix"]+"_00001_.flac"}]}}}

    @unittest.skipUnless(ffprobe_bin() and ffmpeg_bin(), "needs local FFmpeg")
    def test_job_exact_recovery_and_crash_after_import(self):
        rec, graph = self.prepare_job()
        ident = rec["plan_id"]
        wav = self.root / "s.wav"
        flac = self.root / "s.flac"
        wav.write_bytes(self.audio)
        subprocess.run([ffmpeg_bin(),"-v","error","-n","-i",str(wav),str(flac)],check=True)
        self.api.read_output.return_value = flac.read_bytes()
        self.api.submit.return_value = "p1"
        self.assertEqual("prepared", jobs.status(self.root, ident)["status"])
        self.assertEqual("submitted", jobs.submit(self.root,ident,api=self.api)["status"])
        self.assertEqual("submitted", jobs.submit(self.root,ident,api=self.api)["status"])
        self.api.submit.assert_called_once_with(graph)
        self.api.lookup.return_value = self.history(rec, graph)
        old_publish = jobs._publish
        def crash(root,raw,record,path,value):
            if path.endswith("/imported.json"):
                raise OSError("process interrupted after candidate publish")
            return old_publish(root,raw,record,path,value)
        with mock.patch.object(jobs, "_publish", side_effect=crash):
            with self.assertRaises(OSError):
                jobs.recover(self.root,ident,api=self.api)
        self.api.lookup.side_effect=OSError("history no longer available")
        out=jobs.recover(self.root,ident,api=self.api)
        self.assertEqual("needs_review",out["status"])
        self.assertEqual(out,jobs.status(self.root,ident))
        self.assertEqual(out,jobs.recover(self.root,ident,api=self.api))
        self.api.read_output.assert_called_once()
        self.api.submit.assert_called_once()
        artifact=self.root/voice._candidate(self.root,out["candidate_id"],decode=False)["path"]
        with artifact.open("ab") as stream:
            stream.write(b"tampered")
        with self.assertRaises(ValueError):
            jobs.status(self.root,ident)
        with self.assertRaises(ValueError):
            jobs.recover(self.root,ident,api=self.api)
        self.api.submit.assert_called_once()

    def test_job_unknown_response_requires_single_exact_graph(self):
        rec,graph=self.prepare_job()
        ident=rec["plan_id"]
        self.api.submit.side_effect=TimeoutError("lost response")
        self.assertEqual("unconfirmed",jobs.submit(self.root,ident,api=self.api)["status"])
        self.assertEqual("unconfirmed",jobs.submit(self.root,ident,api=self.api)["status"])
        self.api.recent.return_value={}
        self.assertEqual("unconfirmed",jobs.recover(self.root,ident,api=self.api)["status"])
        self.api.recent.return_value={"p1": self.history(rec,graph), "p2":self.history(rec,graph,"p2")}
        with self.assertRaises(ValueError):
            jobs.recover(self.root,ident,api=self.api)
        second,_=self.prepare_job("1"*32)
        with self.assertRaises(ValueError):
            jobs.submit(self.root,second["plan_id"],api=self.api)
        self.api.submit.assert_called_once()
        self.api.recent.return_value={"p1":self.history(rec,graph)}
        self.api.recent.return_value["p1"]["status"]={"status_str":"error","completed":False}
        end = jobs.recover(self.root,ident,api=self.api)
        self.assertEqual("failed",end["status"])
        self.assertEqual("p1",end["prompt_id"])
        self.api.submit.assert_called_once()
        self.api.submit.side_effect=None
        self.api.submit.return_value="p2"
        self.assertEqual("submitted",jobs.submit(self.root,second["plan_id"],api=self.api)["status"])
        self.assertEqual(2,self.api.submit.call_count)

    def test_job_changed_authoring_blocks_all_io(self):
        rec,_=self.prepare_job()
        project=json.loads(self.project.read_bytes())
        project["shots"][0]["narration"]="另一句台词"
        self.project.write_text(json.dumps(project),encoding="utf-8")
        for method in (jobs.submit,jobs.recover):
            with self.assertRaises(ValueError):
                method(self.root,rec["plan_id"],api=self.api)
        self.api.submit.assert_not_called()
        self.api.lookup.assert_not_called()
        self.api.recent.assert_not_called()
        from ai_studio.core.asset_tasks.ledger import storage
        self.revision=storage.sha(self.project.read_bytes())
        second,_=self.prepare_job("7"*32)
        self.assertNotEqual(rec["plan_id"],second["plan_id"])
        self.api.submit.return_value="p-new-dialogue"
        self.assertEqual("submitted",jobs.submit(self.root,second["plan_id"],api=self.api)["status"])
        self.api.submit.assert_called_once()

    def test_v1_cannot_dispatch_and_v2_cannot_manual_import(self):
        rec,_=self.prepared()
        with self.assertRaises(ValueError):
            jobs.submit(self.root,rec["plan_id"],api=self.api)
        v2,_=self.prepare_job()
        with self.assertRaises(ValueError):
            voice.import_history(self.root,v2["plan_id"],"p1",api=self.api)
        self.api.submit.assert_not_called()
        self.api.lookup.assert_not_called()

    def test_job_bounded_attempts_and_stale_graph(self):
        for i in range(jobs._MAX_ATTEMPTS):
            rec,graph = self.prepare_job(f"{i:032x}")
            ident = rec["plan_id"]
            self.api.submit.return_value=f"p{i}"
            self.assertEqual("submitted",jobs.submit(self.root,ident,api=self.api)["status"])
            hist=self.history(rec,graph,f"p{i}")
            hist["status"]={"status_str":"error","completed":False}
            self.api.lookup.return_value=hist
            self.assertEqual("failed",jobs.recover(self.root,ident,api=self.api)["status"])
            self.assertEqual("failed",jobs.recover(self.root,ident,api=self.api)["status"])
        rec,_=self.prepare_job("f"*32)
        with self.assertRaises(ValueError):
            jobs.submit(self.root,rec["plan_id"],api=self.api)
        self.assertEqual(jobs._MAX_ATTEMPTS,self.api.submit.call_count)

    def test_job_refuses_graph_and_model_mutation(self):
        rec, graph = self.prepare_job()
        graph["14"]["inputs"]["seed"] += 1
        p=self.root/rec["graph_path"]
        from ai_studio.core.asset_tasks.ledger import storage
        p.write_bytes(storage.encoded(graph))
        with self.assertRaises(ValueError):
            jobs.submit(self.root,rec["plan_id"],api=self.api)
        self.api.submit.assert_not_called()
        graph["14"]["inputs"]["seed"] -= 1
        p.write_bytes(storage.encoded(graph))
        (self.model/"model.safetensors").write_bytes(b"modified fixture")
        with self.assertRaises(ValueError):
            jobs.submit(self.root,rec["plan_id"],api=self.api)
        self.api.submit.assert_not_called()

    @unittest.skipUnless(ffprobe_bin() and ffmpeg_bin(), "needs local FFmpeg")
    def test_agent_requires_bound_actual_observation_and_distinct_receipt(self):
        # Synthetic silent fixture exercises the API boundary only, never
        # claims to have heard speech; decision verifier is an injected double.
        import types
        import sys
        from ai_studio.core.asset_tasks.ledger import storage
        from ai_studio.core.director.dialogue import normalize_dialogue
        (self.root/"fixture.wav").write_bytes(self.audio)
        sha = storage.sha(self.audio)
        rec = voice.import_audio(self.root,1,"fixture.wav",sha,project_revision=self.revision,authorized=True)
        ref={"run_id":"1"*32,"decision_id":"2"*64}
        windows=[{"start_seconds":0,"end_seconds":0.5}]
        kwargs={"project_revision":self.revision,"offset_seconds":0,"duration_seconds":0.5,
                "windows":windows,"decision_ref":ref}
        binding={"shot_id":1,"candidate_id":rec["candidate_id"],"sha256":sha,
                 "offset_seconds":0,"duration_seconds":0.5,"windows":windows}
        obs={"method":"audio_listen","notes":"test double, not an actual listening claim",
             "evidence":[{"path":rec["path"],"sha256":"0"*64}]}
        decision=types.ModuleType("ai_studio.core.project.decision")
        def verify(root,actual_ref,*,action,binding,for_apply):
            self.assertEqual(ref,actual_ref)
            self.assertEqual("approve_voice",action)
            self.assertEqual(expected,binding)
            return {"actor":"delegated_agent","conclusion":"approve","observation":obs}
        expected=binding
        decision.verify_decision=verify
        before=self.project.read_bytes()
        with mock.patch.dict(sys.modules,{"ai_studio.core.project.decision":decision}):
            with self.assertRaises(ValueError):
                voice.approve(self.root,rec["candidate_id"],sha,**kwargs)
            self.assertEqual(before,self.project.read_bytes())
            obs["evidence"][0]["sha256"]=sha
            with self.assertRaises(ValueError):
                voice.approve(self.root,rec["candidate_id"],sha,confirmed_listen=True,**kwargs)
            out=voice.approve(self.root,rec["candidate_id"],sha,**kwargs)
            approval=storage.document(self.root,voice._base(rec["candidate_id"])+"/approvals/"+out["approval_id"]+".json")
            self.assertEqual("delegated_agent",approval["actor"])
            self.assertEqual(ref,approval["decision_ref"])
            self.assertNotIn("confirmed_listen",approval)
            project=json.loads(self.project.read_bytes())
            shot=project["shots"][0]
            voice.require_voice_binding(self.root,project,shot,normalize_dialogue(project,shot))
            shot["narration"]="台词改变后的镜头"
            with self.assertRaises(ValueError):
                voice.require_voice_binding(self.root,project,shot,normalize_dialogue(project,shot))

    @unittest.skipUnless(ffprobe_bin() and ffmpeg_bin(), "needs local FFmpeg")
    def test_real_decision_ledger_exact_candidate_and_historical_binding(self):
        # This test uses known synthetic silence, no fabricated speech claim.
        # Its asserted observation is fixture provenance only.
        import time
        from ai_studio.core.asset_tasks.ledger import storage
        from ai_studio.core.project import decision
        from ai_studio.core.director.dialogue import normalize_dialogue
        (self.root/"fixture.wav").write_bytes(self.audio)
        sha=storage.sha(self.audio)
        rec=voice.import_audio(self.root,1,"fixture.wav",sha,project_revision=self.revision,authorized=True)
        auth=decision.create_run_authorization(self.root, {
            "request_id":"test-only-no-real-authorization",
            "kind":"comic","actions":["approve_voice"],
            "limits":{"max_jobs":5,"max_steps":20,"max_attempts_per_shot":3,
                      "max_attempts_per_asset":3,"max_attempts_per_voice":3},
            "expires_at":int(time.time())+60,
            "rights":{"original_music":False,"authorized_audio":True,
                      "voice_authorized":True,"music_routes":[],"voice_routes":["design"]},
            "output":{"destination":"output/test.mp4","postprocess":None}
        },expected_revision=self.revision)
        windows=[{"start_seconds":0,"end_seconds":0.5}]
        binding={"shot_id":1,"candidate_id":rec["candidate_id"],"sha256":sha,
                 "offset_seconds":0,"duration_seconds":0.5,"windows":windows}
        observation={"method":"audio_listen","notes":"Synthetic silent test vector, 0.5 second",
                     "evidence":[{"path":rec["path"],"sha256":sha}]}
        ref=decision.record_decision(self.root,auth["run_id"],"approve_voice",binding,
                                     project_revision=self.revision,state_revision="0"*64,observation=observation)
        kwargs={"project_revision":self.revision,"offset_seconds":0,"duration_seconds":0.5,
                "windows":windows,"decision_ref":ref}
        with self.assertRaises(ValueError):
            voice.approve(self.root,rec["candidate_id"],sha,**(kwargs|{"duration_seconds":0.4,"windows":[{"start_seconds":0,"end_seconds":0.4}]}))
        out=voice.approve(self.root,rec["candidate_id"],sha,**kwargs)
        project=json.loads(self.project.read_bytes())
        shot=project["shots"][0]
        voice.require_voice_binding(self.root,project,shot,normalize_dialogue(project,shot))
        decision.revoke(self.root,auth["run_id"],reason="test completed")
        voice.require_voice_binding(self.root,project,shot,normalize_dialogue(project,shot))
        with self.assertRaises(ValueError):
            voice.approve(self.root,rec["candidate_id"],sha,**(kwargs|{"replace":True,"project_revision":out["project_revision"]}))

    def test_known_job_rejects_wrong_history_graph_and_output(self):
        from copy import deepcopy
        rec, graph = self.prepare_job()
        ident=rec["plan_id"]
        self.api.submit.return_value="p1"
        jobs.submit(self.root,ident,api=self.api)
        changed=deepcopy(graph)
        changed["14"]["inputs"]["seed"]+=1
        self.api.lookup.return_value=self.history(rec,changed)
        with self.assertRaises(ValueError):
            jobs.recover(self.root,ident,api=self.api)
        self.api.read_output.assert_not_called()
        history=self.history(rec,graph)
        history["outputs"]["90"]["audio"][0]["filename"]="wrong-prefix_00001_.flac"
        self.api.lookup.return_value=history
        with self.assertRaises(ValueError):
            jobs.recover(self.root,ident,api=self.api)
        self.api.read_output.assert_not_called()
        self.api.submit.assert_called_once()

    def test_changed_dialogue_cannot_escape_unknown_or_submitted_job(self):
        from ai_studio.core.asset_tasks.ledger import storage
        rec,_=self.prepare_job()
        self.api.submit.side_effect=TimeoutError("lost job response")
        self.assertEqual("unconfirmed",jobs.submit(self.root,rec["plan_id"],api=self.api)["status"])
        project=json.loads(self.project.read_bytes())
        original=project["shots"][0]["narration"]
        project["shots"][0]["narration"]="新台词不能越过未知旧作业"
        self.project.write_text(json.dumps(project),encoding="utf-8")
        self.revision=storage.sha(self.project.read_bytes())
        new,_=self.prepare_job("a"*32)
        with self.assertRaisesRegex(ValueError,"原配音作业尚未确认"):
            jobs.submit(self.root,new["plan_id"],api=self.api)
        for method in (jobs.submit,jobs.recover):
            with self.assertRaises(ValueError):
                method(self.root,rec["plan_id"],api=self.api)
        self.api.submit.assert_called_once()
        self.api.lookup.assert_not_called()
        # Restore exact author intent before GET-only recovery of the old job.
        project["shots"][0]["narration"]=original
        self.project.write_text(json.dumps(project),encoding="utf-8")
        graph=json.loads((self.root/rec["graph_path"]).read_bytes())
        self.api.recent.return_value={"p1":self.history(rec,graph)}
        self.api.recent.return_value["p1"]["status"]={"status_str":"running","completed":False}
        self.assertEqual("submitted",jobs.recover(self.root,rec["plan_id"],api=self.api)["status"])
        project["shots"][0]["narration"]="新台词不能越过未知旧作业"
        self.project.write_text(json.dumps(project),encoding="utf-8")
        with self.assertRaisesRegex(ValueError,"原配音作业尚未确认"):
            jobs.submit(self.root,new["plan_id"],api=self.api)
        self.api.submit.assert_called_once()

    @unittest.skipUnless(ffprobe_bin() and ffmpeg_bin(), "needs local FFmpeg")
    def test_completed_prior_dialogue_allows_explicit_new_intent(self):
        from ai_studio.core.asset_tasks.ledger import storage
        rec,graph=self.prepare_job()
        wav=self.root/"s.wav"
        flac=self.root/"s.flac"
        wav.write_bytes(self.audio)
        subprocess.run([ffmpeg_bin(),"-v","error","-n","-i",str(wav),str(flac)],check=True)
        self.api.read_output.return_value=flac.read_bytes()
        self.api.submit.return_value="p1"
        jobs.submit(self.root,rec["plan_id"],api=self.api)
        self.api.lookup.return_value=self.history(rec,graph)
        self.assertEqual("needs_review",jobs.recover(self.root,rec["plan_id"],api=self.api)["status"])
        project=json.loads(self.project.read_bytes())
        project["shots"][0]["narration"]="已完成旧音，现在明确录制不同台词"
        self.project.write_text(json.dumps(project),encoding="utf-8")
        self.revision=storage.sha(self.project.read_bytes())
        new,_=self.prepare_job("b"*32)
        self.api.submit.return_value="p2"
        self.assertEqual("submitted",jobs.submit(self.root,new["plan_id"],api=self.api)["status"])
        self.assertEqual(2,self.api.submit.call_count)
