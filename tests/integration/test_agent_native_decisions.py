"""Delegated Agent receipt integration with synthetic, non-GPU native fixtures."""
from hashlib import sha256
from pathlib import Path
import unittest
from unittest.mock import patch

from ai_studio.core import soundtrack
from ai_studio.core.asset_tasks.ledger import storage
from ai_studio.core.media.utils import ffmpeg_bin, ffprobe_bin
from ai_studio.core.music_timeline import approve_timeline, plan_timeline
from ai_studio.core.postprocess.evidence import export_record
from ai_studio.core.production import director_compose, director_phase, pipeline
from ai_studio.core.production.shot_pipeline.review import review_binding
from ai_studio.core.project import decision
from tests.integration import test_director_011_delivery as delivery_fixtures
from tests.integration import test_soundtrack_011 as sound_fixtures
from tests.unit.test_agent_decision import spec
from tests.unit import test_music_candidates as music_fixture


def create(root, kind, actions):
    return decision.create_run_authorization(
        root, spec(kind=kind, actions=actions),
        expected_revision=storage.sha((root/"project.json").read_bytes()))


def choose(root, auth, action, binding, paths, method):
    evidence = [{"path": p.relative_to(root).as_posix(),
                 "sha256": sha256(p.read_bytes()).hexdigest()} for p in paths]
    return decision.record_decision(
        root, auth["run_id"], action, binding,
        project_revision=storage.sha((root/"project.json").read_bytes()), state_revision="a"*64,
        observation={"method":method, "evidence":evidence,
                     "notes":"Synthetic QA fixture for exact receipt and actor; no model inference."})


@unittest.skipUnless(ffmpeg_bin() and ffprobe_bin(), "requires FFmpeg/ffprobe")
class AgentNativeDecisions(unittest.TestCase):
    def test_unapproved_music_requires_exact_source_and_route_rights(self):
        from ai_studio.core import music
        from ai_studio.core.music.config import ROUTES
        from ai_studio.core.music import storage as ledger
        fixture = music_fixture.MusicLedgerTests("test_import_lock_replace_aba_and_immutability")
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        root = fixture.root.resolve()
        rev = storage.sha((root/"project.json").read_bytes())
        first_route = "ace-step-turbo"
        alt_route = "ace-step-xl-turbo"
        def grant(*, original, imported, route=first_route):
            value = spec(actions=["approve_music", "approve_soundtrack_asset"])
            value["rights"].update(original_music=original, authorized_audio=imported,
                                   music_routes=[{"route_id":route,"license_url":ROUTES[route].license_url}])
            return decision.create_run_authorization(root,value,expected_revision=rev)
        original = grant(original=True, imported=False)
        imported = grant(original=False, imported=True)
        both = grant(original=True, imported=True)
        alt = grant(original=True, imported=False, route=alt_route)
        candidate = music.import_audio(root,fixture.wav.name,fixture.sha,authorized=True,mode="song")
        bind = decision.music_approval_binding(root,candidate["candidate_id"])
        self.assertEqual(bind["source_kind"],"authorized_local_audio")
        self.assertIsNone(bind["license_url"])
        with self.assertRaisesRegex(ValueError,"导入音频"):
            choose(root,original,"approve_music",bind,[root/bind["path"]],"audio_listen")
        # Even a self-consistent, apparently allowed metadata substitution must
        # fail against the actual native source (the same candidate id and SHA).
        forged = bind | {"source_kind":"generated","route_id":first_route,
                         "license_url":ROUTES[first_route].license_url}
        with self.assertRaisesRegex(ValueError,"音源"):
            decision.require_action(root,original["run_id"],"approve_music",forged)
        with self.assertRaises(ValueError):
            decision.require_action(root,imported["run_id"],"approve_music",bind|{"mode":"sfx"})
        ref = choose(root,imported,"approve_music",bind,[root/bind["path"]],"audio_listen")
        decision.verify_decision(root,ref,action="approve_music",binding=bind,for_apply=True)
        native = music.approve(root,candidate["candidate_id"],candidate["sha256"])
        decision.revoke(root,imported["run_id"],reason="synthetic import complete")
        self.assertEqual(music.selected_track(root),native)
        decision.verify_decision(root,ref,action="approve_music",binding=bind)
        with self.assertRaisesRegex(ValueError,"撤销"):
            decision.verify_decision(root,ref,action="approve_music",binding=bind,for_apply=True)

        fake = fixture._fake()
        made = music.render(root,first_route,seed=0,confirm_original=True,accept_license=True,api=fake)
        self.assertEqual(made["state"],"ready")
        generated = decision.music_approval_binding(root,made["candidate_id"])
        self.assertEqual(generated["source_kind"],"generated")
        self.assertEqual(generated["license_url"],ROUTES[first_route].license_url)
        for unauthorized in (imported, alt):
            with self.subTest(unauthorized=unauthorized["run_id"]), self.assertRaises(ValueError):
                choose(root,unauthorized,"approve_music",generated,[root/generated["path"]],"audio_listen")
        active_import_only = grant(original=False, imported=True)
        with self.assertRaisesRegex(ValueError,"原创"):
            decision.require_action(root,active_import_only["run_id"],"approve_music",generated)
        for spoofed in (generated|{"license_url":"https://invalid.example/license"},
                        generated|{"source_kind":"authorized_local_audio","route_id":"imported","license_url":None},
                        generated|{"mode":"instrumental"}):
            with self.subTest(spoofed=spoofed), self.assertRaises(ValueError):
                decision.require_action(root,both["run_id"],"approve_music",spoofed)
        gen_ref = choose(root,original,"approve_music",generated,[root/generated["path"]],"audio_listen")
        decision.verify_decision(root,gen_ref,action="approve_music",binding=generated,for_apply=True)
        # Explicitly invalidate the old native original confirmation. Rebuild
        # its linked result as the native envelope alone is not user consent.
        prefix = ledger.base(made["candidate_id"])
        old_start = ledger.read(root,prefix+"/start.json")
        old_result = ledger.read(root,prefix+"/result.json")
        self.assertIs(old_start["original_confirmed"],True)
        # Tampering with the original source must fail, even before playback.
        tampered = old_start|{"original_confirmed":False}
        (root/(prefix+"/start.json")).write_bytes(ledger.record_bytes(tampered))
        with self.assertRaises(ValueError):
            decision.verify_decision(root,gen_ref,action="approve_music",binding=generated,for_apply=True)
        (root/(prefix+"/start.json")).write_bytes(ledger.record_bytes(old_start))
        self.assertEqual(ledger.read(root,prefix+"/result.json"),old_result)
        decision.verify_decision(root,gen_ref,action="approve_music",binding=generated,for_apply=True)

    def test_soundtrack_library_does_not_escape_audio_source_rights(self):
        from ai_studio.core.soundtrack import library
        fixture = music_fixture.MusicLedgerTests("test_import_lock_replace_aba_and_immutability")
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        root=fixture.root.resolve()
        item=library.import_asset(root,"sample",fixture.wav.name,fixture.sha,authorized=True)
        binding=decision.soundtrack_asset_approval_binding(root,item["asset_id"],item["sha256"])
        self.assertEqual(binding["source_kind"],"authorized_local_audio")
        value=spec(actions=["approve_soundtrack_asset"])
        rev=storage.sha((root/"project.json").read_bytes())
        original=decision.create_run_authorization(root,value,expected_revision=rev)
        with self.assertRaisesRegex(ValueError,"已有声音"):
            choose(root,original,"approve_soundtrack_asset",binding,[root/binding["path"]],"audio_listen")
        value["rights"]["authorized_audio"]=True
        audio=decision.create_run_authorization(root,value,expected_revision=rev)
        ref=choose(root,audio,"approve_soundtrack_asset",binding,[root/binding["path"]],"audio_listen")
        decision.verify_decision(root,ref,action="approve_soundtrack_asset",binding=binding,for_apply=True)
        wrong=binding|{"import_sha256":"0"*64}
        with self.assertRaises(ValueError):
            decision.require_action(root,audio["run_id"],"approve_soundtrack_asset",wrong)
        library.approve_asset(root,item["asset_id"],item["sha256"])
        self.assertEqual(library.read_asset(root,item["asset_id"],item["sha256"],require_approved=True)["status"],"approved")

    def test_agent_plan_still_final_and_derivative_provenance(self):
        f = delivery_fixtures.DirectorEndToEnd("test_mv_shots_compose_exact_cuts_and_independent_lyrics")
        f.setUp()
        self.addCleanup(f.doCleanups)
        root = f.root
        f.init("mv", {"title":"Synthetic", "music":{"lyrics":"[Instrumental]","duration":4},
                      "production":{"flow":{"sections":[{"id":"s","start_seconds":0,"end_seconds":4}]}},
                      "shots":[f.shot(1)]})
        f.audio("source.wav",4,mode="instrumental")
        approve_timeline(root, plan_timeline(root)["timeline_id"])
        auth = create(root, "mv", ["approve_plan","select_stills","select_final"])

        def reviewed():
            plan = pipeline.plan_project(root)
            pid = plan["plan_id"]
            result = pipeline.review_project(root,pid)
            index = root/result["path"]
            binding=review_binding(root,pid)
            ref=choose(root,auth,"approve_plan",binding,[index,index.parent/"plan.json"],"actual_review")
            pipeline.review_project(root,pid,approve=True,decision_ref=ref)
            record=storage.document(root,(index.parent/"approval.json").relative_to(root).as_posix())
            self.assertEqual(record["decision"],"explicit-delegated-agent-approve-plan")
            self.assertEqual(record["decision_ref"],ref)
            pipeline._review(root,plan,"check")
            return plan,ref

        still,_=reviewed()
        client=f.fake("workflows/production_zimage_t2i_api.json")
        with patch("ai_studio.core.production.routing.LocalVisualClient",return_value=client):
            candidate=pipeline.render_shot(root,1,still["plan_id"])
        selection={"1":candidate["attempt_id"]}
        bind=director_phase.selection_binding(root,still["plan_id"],selection)
        ref=choose(root,auth,"select_stills",bind,[root/candidate["artifact"]["path"]],"image_view")
        with self.assertRaises((OSError,ValueError)):
            director_phase.advance(root,still["plan_id"],selection,
                                   decision_ref=ref|{"decision_id":"0"*64})
        phase=director_phase.advance(root,still["plan_id"],selection,decision_ref=ref)
        frames=storage.document(root,f'output/production/director/frames/{phase["frames_id"]}.json')
        self.assertEqual(frames["schema_version"],2)
        self.assertEqual(frames["decision_ref"],ref)
        self.assertEqual(frames["decision"],"explicit-delegated-agent-select-stills")

        video,_=reviewed()
        clip=f.old_video_fixture(video["shots"][0]["route"]["render_frames"])
        desktop=f.fake("workflows/production_director_i2v_api.json",movie=clip.read_bytes())
        with patch("ai_studio.core.production.routing.LocalVisualClient",return_value=desktop):
            take=pipeline.render_shot(root,1,video["plan_id"])
        selection={"1":take["attempt_id"]}
        bind=director_compose.compose_binding(root,video["plan_id"],selection,"output/master.mp4")
        ref=choose(root,auth,"select_final",bind,[root/take["artifact"]["path"]],"video_view")
        with self.assertRaises(ValueError):
            director_compose.compose(root,video["plan_id"],selection,"output/other.mp4",decision_ref=ref)
        self.assertFalse((root/"output/other.mp4").exists())
        result=director_compose.compose(root,video["plan_id"],selection,"output/master.mp4",decision_ref=ref)
        self.assertEqual(result["decision"],"explicit-delegated-agent-select-final")
        self.assertEqual(result["decision_ref"],ref)
        verified=export_record(root,result["export_id"])
        self.assertEqual(result["sha256"],verified["sha256"])
        decision.revoke(root,auth["run_id"],reason="fixture complete")
        # A previously delivered valid master remains eligible after revocation.
        self.assertEqual(export_record(root,result["export_id"]),verified)
        path=root/decision.BASE/ref["run_id"]/f'decisions/{ref["decision_id"]}.json'
        record=storage.document(root,path.relative_to(root).as_posix())
        path.write_bytes(storage.encoded(record|{"conclusion":"reject"}))
        with self.assertRaises(ValueError):
            export_record(root,result["export_id"])

    def test_agent_mix_and_historical_plan_approval(self):
        f=sound_fixtures.SoundtrackTests("test_real_mix_crossfade_duck_silence_keeps_voice_and_no_double_mix")
        f.setUp()
        self.addCleanup(f.doCleanups)
        root=f.root
        a=f.asset("first",4000)
        f.authored([sound_fixtures.cue("first","bgm",a,0,4,scene_id="scene")])
        value=soundtrack.plan(root)
        auth=create(root,"comic",["approve_soundtrack","mix_soundtrack"])
        binding=soundtrack.approval_binding(root,value["plan_id"])
        paths=[root/x["path"] for x in binding["sources"]]
        self.assertGreater(len(paths),0)
        with self.assertRaises(ValueError):
            choose(root,auth,"approve_soundtrack",binding,[root/"project.json"],"technical_check")
        ref=choose(root,auth,"approve_soundtrack",binding,paths,"audio_listen")
        approval=soundtrack.approve(root,value["plan_id"],decision_ref=ref)
        rec=storage.document(root,f'output/soundtrack/plans/{value["plan_id"]}/approval.json')
        self.assertEqual(rec["decision"],"explicit-delegated-agent-approve-soundtrack")
        self.assertEqual(rec["decision_ref"],ref)
        self.assertEqual(rec["schema_version"],2)
        mixed=soundtrack.mix(root,value["plan_id"])
        self.assertEqual(mixed["approval_id"],approval["approval_id"])
        decision.revoke(root,auth["run_id"],reason="fixture complete")
        self.assertEqual(soundtrack.require_mix(root),mixed)


    def test_compose_preflight_blocks_declared_missing_bgm(self):
        f=delivery_fixtures.DirectorEndToEnd("test_animation_voiceover_and_authorized_bgm_mix")
        f.setUp()
        self.addCleanup(f.doCleanups)
        f.init("comic", {"title":"Synthetic","music":{"duration":4,"lyrics":"[Instrumental]"},
                         "production":{"flow":{"scenes":[{"id":"s","shot_ids":[1]}]}},
                         "shots":[f.shot(1)]})
        f.render_stills_then_advance()
        plan, selection=f.render_videos()
        f.approve_visuals(plan,selection)
        with self.assertRaisesRegex(ValueError,"声明了漫剧配乐"):
            director_compose.compose_binding(f.root,plan["plan_id"],selection,"output/missing-bgm.mp4")
        self.assertFalse((f.root/"output/missing-bgm.mp4").exists())
