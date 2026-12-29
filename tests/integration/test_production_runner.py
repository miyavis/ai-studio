"""Real temporary production graphs and FFmpeg; synthetic ComfyUI inference only."""
import unittest
import json
import subprocess
from unittest.mock import patch

from ai_studio.core.media.utils import ffmpeg_bin, ffprobe_bin
from ai_studio.core.music.config import ROUTES,intent
from ai_studio.core.music.graphs import compile_graph
from tests.unit import test_music_candidates as music_fixture
from ai_studio.core.project import decision
from ai_studio.core.production import pipeline
from ai_studio.core.production.runner import engine
from ai_studio.core.production.runner.native import Native
from tests.unit.test_production_runner import authorize
from tests.integration import test_director_011_delivery as fixtures
from ai_studio.core.music_timeline import approve_timeline,plan_timeline


@unittest.skipUnless(ffmpeg_bin() and ffprobe_bin(),"requires ffmpeg")
class RealRunnerLoop(unittest.TestCase):
    def drive(self,kind):
        fx=fixtures.DirectorEndToEnd("test_mv_shots_compose_exact_cuts_and_independent_lyrics")
        fx.setUp()
        self.addCleanup(fx.doCleanups)
        if kind=="mv":
            fx.init("mv",{"title":"Runner","music":{"lyrics":"[Instrumental]","tags":"gentle instrumental textures","duration":4},
                          "production":{"flow":{"sections":[{"id":"a","start_seconds":0,"end_seconds":4}]}},
                          "shots":[fx.shot(1)]})
            wav=fx.audio("music.wav",4)
        else:
            fx.init("comic",{"title":"Runner","music":{"duration":4,"lyrics":"[Instrumental]"},
                             "production":{"flow":{"scenes":[{"id":"s","shot_ids":[1]}]}},
                             "shots":[fx.shot(1)]})
            wav=fx.audio("bgm.wav",4)
        rights={"original_music":True,"music_routes":[{"route_id":"ace-step-turbo","license_url":ROUTES["ace-step-turbo"].license_url}]} if kind=="mv" else None
        rid=authorize(fx.root,kind,["render_music","recover_music","import_music","approve_music","approve_timeline","review_plan","approve_plan","render_shot","recover_shot","select_stills","select_final"],
                      rights=rights,max_jobs=4,max_steps=15)
        stills=fx.fake("workflows/production_zimage_t2i_api.json")
        original_wait=stills.wait
        def accepted_only(job):
            raise TimeoutError("runner returns accepted visual job")
        stills.wait=accepted_only
        stills.lookup=original_wait
        native=Native(visual_client=stills,history_client=stills)
        def approve_packet(packet):
            step=packet["next"];a=step["action"];b=step["binding"]
            if a=="approve_plan":
                evidence=step["evidence"]["files"]
                method="actual_review"
            elif a=="approve_music":
                evidence=[{"path":b["path"],"sha256":b["sha256"],"kind":"audio"}]
                method="audio_listen"
            elif a=="approve_timeline":
                audio=step["evidence"]["audio"]
                evidence=[{"path":audio["relpath"],"sha256":audio["sha256"],"kind":"audio"}]
                method="mixed_review"
            else:
                evidence=[{k:r["artifact"][k] for k in ("path","sha256","kind")} for r in b["selection"]]
                method="image_view" if a=="select_stills" else "video_view"
            return decision.record_decision(fx.root,rid,a,b,
                         project_revision=packet["project_revision"],state_revision=packet["state_revision"],
                         observation={"method":method,"evidence":evidence,"notes":"synthetic fixture evidence for regression"})

        def approve_audio(packet):
            self.assertEqual(packet["status"],"needs_choice",packet)
            if kind=="mv":
                flac=fx.root/"test_music.flac"
                subprocess.run([ffmpeg_bin(),"-v","error","-n","-i",str(wav),str(flac)],check=True)
                payload=intent(json.loads(fx.path.read_bytes()),"ace-step-turbo","instrumental")
                m=music_fixture.FakeComfy(compile_graph(payload,12,"studio_music_test"),flac.read_bytes())
                m.hold=True
                native.music_client=m
                packet=engine.run(fx.root,rid,adapter=native,choice={"action":"render_music","route_id":"ace-step-turbo","seed":12})
                self.assertEqual(packet["status"],"waiting",packet)
                self.assertEqual(len(m.posts),1)
                packet=engine.run(fx.root,rid,adapter=native)
                self.assertEqual(len(m.posts),1)
            else:
                packet=engine.run(fx.root,rid,adapter=native,choice={"action":"import_music","path":wav.name,"sha256":fixtures.bytes_sha(wav)})
            self.assertEqual(packet["status"],"needs_choice",packet)
            choice={"action":"approve_music","candidate_id":packet["candidates"][0]["candidate_id"]}
            # Neither a generated route outside the grant nor an imported source
            # without authorized_audio may be newly approved.
            denied=authorize(fx.root,kind,["approve_music"],
                rights={"original_music":True,"authorized_audio":False,"music_routes":[]})
            with self.assertRaises(ValueError):
                engine.run(fx.root,denied,adapter=native,choice=choice)
            packet=engine.run(fx.root,rid,adapter=native,choice=choice)
            self.assertEqual(packet["next"]["action"],"approve_music",packet)
            packet=engine.run(fx.root,rid,adapter=native,choice=choice,decision_ref=approve_packet(packet))
            if kind=="mv":
                self.assertEqual(packet["next"]["action"],"approve_timeline",packet)
                packet=engine.run(fx.root,rid,adapter=native,decision_ref=approve_packet(packet))
            return packet

        packet=engine.run(fx.root,rid,adapter=native)
        if kind=="mv":
            packet=approve_audio(packet)
        self.assertEqual(packet["status"],"needs_decision",packet)
        self.assertEqual(packet["next"]["action"],"approve_plan")
        packet=engine.run(fx.root,rid,adapter=native,decision_ref=approve_packet(packet))
        self.assertEqual(packet["status"],"waiting",packet)
        self.assertEqual(len(stills.jobs),1)
        packet=engine.run(fx.root,rid,adapter=native)
        self.assertEqual(packet["status"],"needs_choice",packet)
        self.assertEqual(len(stills.jobs),1)
        self.assertEqual(packet["choice_action"],"select_stills")
        selection={sid:options[0]["attempt_id"] for sid,options in packet["options"].items()}
        choice={"action":"select_stills","selection":selection}
        packet=engine.run(fx.root,rid,adapter=native,choice=choice)
        self.assertEqual(packet["status"],"needs_decision",packet)
        packet=engine.run(fx.root,rid,adapter=native,choice=choice,decision_ref=approve_packet(packet))
        self.assertEqual(packet["next"]["action"],"approve_plan",packet)
        plan=pipeline.plan_project(fx.root)
        video=fx.old_video_fixture(plan["shots"][0]["route"]["render_frames"])
        videos=fx.fake("workflows/production_director_i2v_api.json",movie=video.read_bytes())
        native.visual_client=videos
        packet=engine.run(fx.root,rid,adapter=native,decision_ref=approve_packet(packet))
        if kind=="comic":
            # A rendered and technically valid video does not unlock soundtrack.
            self.assertEqual(packet["status"], "blocked", packet)
            self.assertEqual(packet["pending_visual_review"], [1])
            candidate = packet["options"]["1"][0]
            aid, pin = candidate["attempt_id"], candidate["artifact"]["sha256"]
            args = ["video-visual-review", 1, aid, "--sha256", pin,
                    "--notes", "Synthetic regression primary visual observation",
                    "--independent-notes", "Synthetic regression independent confirmation"]
            invalid = list(args)
            invalid[4] = "0" * 64
            self.assertEqual(fx.cli(*invalid, success=False)["status"], "blocked")
            review = fx.cli(*args)
            self.assertEqual(review["status"], "reviewed")
            review_file = fx.root / review["path"]
            original = review_file.read_bytes()
            changed = json.loads(original)
            changed["artifact"]["sha256"] = "0" * 64
            review_file.write_text(json.dumps(changed))
            self.assertEqual(engine.run(fx.root, rid, adapter=native)["pending_visual_review"], [1])
            review_file.write_bytes(original)
            packet = engine.run(fx.root, rid, adapter=native)
            self.assertEqual(packet["status"],"needs_choice",packet)
            self.assertEqual(packet["choice_action"],"render_music")
            self.assertEqual(len(videos.jobs),1)
            packet=approve_audio(packet)
            self.assertEqual(pipeline.plan_project(fx.root)["plan_id"],plan["plan_id"])
        self.assertEqual(packet["choice_action"],"select_final")
        choice={"action":"select_final","selection":{sid:options[0]["attempt_id"] for sid,options in packet["options"].items()}}
        packet=engine.run(fx.root,rid,adapter=native,choice=choice)
        self.assertEqual(packet["status"],"needs_decision",packet)
        ref=approve_packet(packet)
        if kind=="comic":
            from ai_studio.core.production.runner import ledger
            from ai_studio.core.production import director_job
            append=ledger.append
            def crash_before_result(root,run_id,rows,data):
                if data["kind"]=="result":
                    raise OSError("crash after composition")
                return append(root,run_id,rows,data)
            with patch.object(ledger,"append",side_effect=crash_before_result):
                with self.assertRaises(OSError):
                    engine.run(fx.root,rid,adapter=native,choice=choice,decision_ref=ref)
            master=fx.root/"output/test.mp4"
            before=master.read_bytes()
            manifest=next((fx.root/"output/production/director/exports").glob("*/export.json"))
            original_manifest=manifest.read_bytes()
            with patch.object(director_job,"compose",side_effect=AssertionError("must not rerender")):
                wrong=json.loads(original_manifest)
                wrong["decision_ref"]["decision_id"]="0"*64
                manifest.write_bytes(pipeline._bytes(wrong))
                self.assertEqual(engine.run(fx.root,rid,adapter=native)["status"],"interrupted")
                manifest.write_bytes(original_manifest)
                sidecar=fx.root/next(iter(json.loads(original_manifest)["sidecars"].values()))
                content=sidecar.read_bytes()
                sidecar.unlink()
                self.assertEqual(engine.run(fx.root,rid,adapter=native)["status"],"interrupted")
                sidecar.write_bytes(content+b"changed subtitle")
                self.assertEqual(engine.run(fx.root,rid,adapter=native)["status"],"interrupted")
                sidecar.write_bytes(content)
                wrong=json.loads(original_manifest)
                name=next(iter(wrong["sidecars"]))
                wrong["sidecars"][name]="output/nonexistent-subtitle.srt"
                manifest.write_bytes(pipeline._bytes(wrong))
                self.assertEqual(engine.run(fx.root,rid,adapter=native)["status"],"interrupted")
                manifest.write_bytes(original_manifest)
                master.write_bytes(before+b"changed")
                self.assertEqual(engine.run(fx.root,rid,adapter=native)["status"],"interrupted")
                master.write_bytes(before)
                packet=engine.run(fx.root,rid,adapter=native)
            self.assertTrue(any(e.get("reconciled") for e in ledger.events(fx.root,rid) if e["kind"]=="result"))
        else:
            packet=engine.run(fx.root,rid,adapter=native,choice=choice,decision_ref=ref)
        self.assertEqual(packet["status"],"completed",packet)
        self.assertEqual(fixtures.bytes_sha(fx.root/"output/test.mp4"),packet["export"]["sha256"])
        self.assertEqual(len(stills.jobs),1); self.assertEqual(len(videos.jobs),1)
        again=engine.run(fx.root,rid,adapter=native)
        self.assertEqual(again["status"],"completed",again)
        self.assertEqual(len(stills.jobs),1);self.assertEqual(len(videos.jobs),1)

    def test_mv(self): self.drive("mv")
    def test_comic(self): self.drive("comic")

    def test_generated_voice_native_prepare_submit_recover_and_approve(self):
        from tests.integration import test_director_voice as voice_fixture
        from ai_studio.core.project import director_voice_jobs
        from ai_studio.core.project import director_voice as voice
        fx=voice_fixture.VoiceTests("test_local_design_and_preset_preserve_author_voice")
        fx.setUp()
        self.addCleanup(fx.doCleanups)
        rid=authorize(fx.root,"comic",["prepare_voice","render_voice","recover_voice","approve_voice"],
                      rights={"voice_authorized":True,"voice_routes":["design"]})
        native=Native(voice_client=fx.api)
        packet=engine.run(fx.root,rid,adapter=native)
        self.assertEqual(packet["choice_action"],"prepare_voice",packet)
        fx.api.submit.return_value="p1"
        choice={"action":"prepare_voice","shot_id":1,"model_dir":str(fx.model),"voice_route":"design","seed":12}
        packet=engine.run(fx.root,rid,adapter=native,choice=choice)
        self.assertEqual(packet["status"],"waiting",packet)
        result=packet["last_result"]
        self.assertEqual(result["status"],"submitted")
        pid=result["plan_id"]
        graph=json.loads((fx.root/voice._base(pid)/"graph.json").read_bytes())
        fx.api.lookup.return_value={"prompt":[0,"p1",graph],"status":{"status_str":"success","completed":True},
               "outputs":{"90":{"audio":[{"type":"output","subfolder":"",
               "filename":graph["90"]["inputs"]["filename_prefix"]+"_00001_.flac"}]}}}
        wav=fx.root/"test.wav"; flac=fx.root/"test.flac"
        wav.write_bytes(fx.audio)
        subprocess.run([ffmpeg_bin(),"-v","error","-n","-i",str(wav),str(flac)],check=True)
        fx.api.read_output.return_value=flac.read_bytes()
        packet=engine.run(fx.root,rid,adapter=native)
        self.assertEqual(packet["choice_action"],"approve_voice",packet)
        candidate=packet["candidate"]
        choice={"action":"approve_voice","candidate_id":candidate["candidate_id"],"offset_seconds":0,
                "duration_seconds":0.5,"windows":[{"start_seconds":0,"end_seconds":0.5}]}
        packet=engine.run(fx.root,rid,adapter=native,choice=choice)
        self.assertEqual(packet["status"],"needs_decision",packet)
        ref=decision.record_decision(fx.root,rid,"approve_voice",packet["next"]["binding"],
                    project_revision=packet["project_revision"],state_revision=packet["state_revision"],
                    observation={"method":"audio_listen","evidence":[{"path":candidate["path"],"sha256":candidate["audio"]["sha256"]}],
                                 "notes":"actual synthetic fixture audio for regression"})
        packet=engine.run(fx.root,rid,adapter=native,choice=choice,decision_ref=ref)
        self.assertEqual(packet["status"],"blocked",packet) # next visual action not authorized
        project=json.loads(fx.project.read_bytes())
        self.assertTrue(project["shots"][0]["production"]["dialogue"]["audio"]["approved"])
        self.assertEqual(director_voice_jobs.status(fx.root,pid)["attempt_nonce"],result["attempt_nonce"])
        fx.api.submit.assert_called_once()
        fx.api.lookup.assert_called_once()

    def test_asset_native_render_review_and_registration(self):
        from tests.integration import test_asset_render as asset_fixture
        fx=asset_fixture.AssetRenderTest("test_plan_read_only_stable_unrelated_project_change")
        fx.setUp()
        self.addCleanup(fx.doCleanups)
        api=fx.client()
        class AssetOnly(Native):
            def observe(self,root,spec,rows,choice):
                project=json.loads((root/"project.json").read_bytes())
                return self.assets(root,project,rows,choice,fixtures.bytes_sha(root/"project.json")) or (None,{"status":"completed"})
        native=AssetOnly(visual_client=api)
        rid=authorize(fx.root,"comic",["render_asset","review_asset","approve_asset","promote_asset"])
        packet=engine.run(fx.root,rid,adapter=native)
        self.assertEqual(packet["status"],"needs_decision",packet)
        for action,method in [("approve_asset","image_view"),("promote_asset","technical_check")]:
            self.assertEqual(packet["next"]["action"],action,packet)
            binding=packet["next"]["binding"]
            ref=decision.record_decision(fx.root,rid,action,binding,project_revision=packet["project_revision"],
                          state_revision=packet["state_revision"],observation={"method":method,"notes":"actual synthetic image fixture",
                          "evidence":[{"path":binding["path"],"sha256":binding["sha256"]}]})
            if action=="approve_asset":
                # Crash after real neutral approval but before runner result is appended.
                # Resume must recognize the exact receipt and no new POST.
                from ai_studio.core.production.runner import ledger
                append=ledger.append
                def interrupted(root,run_id,rows,data):
                    if data["kind"]=="result":
                        raise OSError("simulated runner interruption after native approval")
                    return append(root,run_id,rows,data)
                with patch.object(ledger,"append",side_effect=interrupted):
                    with self.assertRaises(OSError):
                        engine.run(fx.root,rid,adapter=native,decision_ref=ref)
                packet=engine.run(fx.root,rid,adapter=native)
                self.assertEqual(packet["status"],"needs_decision",packet)
                self.assertEqual(packet["recent_decisions"][-1]["actor"],"delegated_agent")
                self.assertTrue(packet["recent_decisions"][-1]["native_links"])
            else:
                packet=engine.run(fx.root,rid,adapter=native,decision_ref=ref)
        self.assertEqual(packet["status"],"completed",packet)
        api.submit.assert_called_once()
        status=engine.status(fx.root,rid,adapter=native)
        self.assertEqual(len(status["recent_decisions"]),2)
        link=status["recent_decisions"][0]["native_links"][-1]
        (fx.root/link["path"]).write_bytes(b"tampered")
        with self.assertRaisesRegex(ValueError,"native receipt linked"):
            engine.status(fx.root,rid,adapter=native)
        api.submit.assert_called_once()
