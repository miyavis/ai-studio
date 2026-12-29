"""Synthetic non-musical QA tones only; no model or user-project access."""
import io
import json
import math
import os
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import unittest
from unittest import mock
import wave

from ai_studio.core import soundtrack
from ai_studio.core.asset_tasks.ledger import storage
from ai_studio.core.media.utils import ffmpeg_bin,ffprobe_bin
from ai_studio.core.project.director_init import initialize

RATE=48000


def fixture(seconds,level):
    # Electrical-style constant PCM stimulus: testing exact fades/gains,
    # not a generated musical work.
    data=io.BytesIO()
    with wave.open(data,"wb") as w:
        w.setparams((1,2,RATE,0,"NONE","not compressed"))
        w.writeframes(struct.pack("<h",level)*round(seconds*RATE))
    return data.getvalue()


def save(root,doc):
    (root/"project.json").write_text(json.dumps(doc,ensure_ascii=False),encoding="utf-8")


def project(root,*,dialogue=False):
    doc={"title":"Synthetic audio QA","shots":[{"shot_id":1,"duration":4},
                                        {"shot_id":2,"duration":4}],
         "production":{"flow":{"scenes":[{"id":"scene","shot_ids":[1,2]}]}}}
    if dialogue:
        wav=fixture(2,5000)
        (root/"dialogue.wav").write_bytes(wav)
        doc["shots"][0].update(narration="测试用虚构旁白。",speaker="旁白",
                              production={"dialogue":{"mode":"voiceover","mouth_visible":False,
                              "speaker":"旁白","audio":{"path":"dialogue.wav","sha256":storage.sha(wav),
                              "approved":True,"offset_seconds":0,"duration_seconds":2},
                              "windows":[{"start_seconds":0.5,"end_seconds":1.5}]}})
    save(root,doc)
    preview=initialize(root,"comic")
    initialize(root,"comic",project_revision=preview["project_revision"])
    return json.loads((root/"project.json").read_bytes())


def cue(ident,role,sha,start,end,*,asset=None,gain=0,fade_in=0,fade_out=0,**anchors):
    return {"id":ident,"role":role,"source":{"asset_id":asset or ident,"sha256":sha},
            "start_seconds":start,"end_seconds":end,"offset_seconds":0,"gain_db":gain,
            "fade_in_seconds":fade_in,"fade_out_seconds":fade_out,**anchors}


@unittest.skipUnless(ffmpeg_bin() and ffprobe_bin(),"需要 FFmpeg+ffprobe")
class SoundtrackTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name).resolve()
        self.doc=project(self.root,dialogue=True)
    def asset(self,name,level,seconds=8,*,approve=True):
        raw=fixture(seconds,level)
        (self.root/(name+".wav")).write_bytes(raw)
        sha=storage.sha(raw)
        row=soundtrack.import_asset(self.root,name,name+".wav",sha,authorized=True)
        self.assertEqual("candidate",row["status"])
        if approve:
            row=soundtrack.approve_asset(self.root,name,sha)
            self.assertEqual("approved",row["status"])
        return sha
    def authored(self,cues,**kwargs):
        self.doc["production"]["soundtrack"]={"enabled":True,"cues":cues,"master_gain_db":0,
                                              "dialogue_gain_db":0,"duck_db":-12,**kwargs}
        save(self.root,self.doc)
    def mixed(self):
        plan=soundtrack.plan(self.root)
        with self.assertRaisesRegex(ValueError,"尚未批准"):
            soundtrack.mix(self.root,plan["plan_id"])
        soundtrack.approve(self.root,plan["plan_id"])
        return plan,soundtrack.mix(self.root,plan["plan_id"])

    def test_real_mix_crossfade_duck_silence_keeps_voice_and_no_double_mix(self):
        a,b,sfx=self.asset("first",4000),self.asset("second",6000),self.asset("impact",3000)
        self.authored([
            cue("first","bgm",a,0,4,fade_out=1,scene_id="scene"),
            cue("second","character",b,3,8,fade_in=1,fade_out=.5,scene_id="scene"),
            cue("impact","sfx",sfx,.75,1,shot_id=1),
            {"id":"suspend","role":"silence","start_seconds":1.1,"end_seconds":1.3,"shot_id":1},
        ])
        self.assertTrue(soundtrack.validate_edit(self.root,self.doc)["valid"])
        plan,result=self.mixed()
        self.assertEqual(plan["total_samples"],8*RATE)
        self.assertEqual(plan["duck_windows"],[[RATE//2,3*RATE//2]])
        self.assertEqual(len(plan["dialogue"]),1)
        self.assertTrue(plan["overlaps"][0]["crossfade"])
        self.assertEqual(result["metrics"]["clipping"],False)
        self.assertTrue(math.isfinite(result["metrics"]["integrated_lufs"]))
        self.assertEqual(result,soundtrack.require_mix(self.root))
        self.assertEqual(result,soundtrack.mix(self.root,plan["plan_id"]))
        self.assertEqual("mixed",soundtrack.status(self.root)["timeline"]["status"])
        with wave.open(str(self.root/result["path"]),"rb") as wav:
            self.assertEqual(wav.getparams()[:4],(2,2,RATE,8*RATE))
            def at(t):
                wav.setpos(round(t*RATE))
                return struct.unpack("<hh",wav.readframes(1))[0]
            self.assertGreater(at(.25),at(.6)) # dialogue ducks actual score
            self.assertGreater(at(.8),at(.6)) # shot SFX rides over duck
            self.assertGreater(at(.6),at(1.2)) # silence mutes score & leaves voice
            self.assertGreater(at(1.2),0)
            self.assertGreater(at(2.5),at(7.99)) # fade out effective
            self.assertGreater(at(3.5),at(2.5))  # overlapping two explicit ramps
        # Actual composer helper stages only the approved WAV, never the old
        # voice slot or BGM even if historic music config exists.
        from ai_studio.core.production import director_compose
        plan_stub={"shots":[{"shot":{"narration":"测试用虚构旁白。"},
                     "dialogue":{"windows":[{"start_seconds":.5,"end_seconds":1.5}],
                                 "audio":{"path":"ignored.wav"}},
                     "route":{"timing":{"start_frame":0}}}],"production_flow":{"background_music":None}}
        with tempfile.TemporaryDirectory() as t, mock.patch.object(director_compose,"_voice_slot",side_effect=AssertionError("double dialogue")):
            args,mapping,duration,docs=director_compose._comic_audio_and_subtitles(
                self.root,{"music":{"tags":"old"}},plan_stub,Path(t),8,approved_mix=result)
            self.assertEqual(mapping,["-map","1:a:0"])
            self.assertEqual(duration,8)
            self.assertIn("00:00:00,500",docs["字幕.srt"].decode())
            self.assertEqual(storage.sha(Path(args[-1]).read_bytes()),result["sha256"])

    def test_unapproved_timing_and_tampering_block(self):
        sha=self.asset("raw",1000,approve=False)
        self.authored([cue("raw","bgm",sha,0,4)])
        with self.assertRaisesRegex(ValueError,"尚未明确"):
            soundtrack.plan(self.root)
        soundtrack.approve_asset(self.root,"raw",sha)
        plan=soundtrack.plan(self.root)
        soundtrack.approve(self.root,plan["plan_id"])
        # Even after approved plan, changed cue boundaries require a new ID.
        self.doc["production"]["soundtrack"]["cues"][0]["gain_db"]=-3
        save(self.root,self.doc)
        with self.assertRaises(ValueError):
            soundtrack.mix(self.root,plan["plan_id"])
        next_plan,result=self.mixed()
        mixfile=self.root/result["path"]
        mixfile.write_bytes(fixture(8,500))
        with self.assertRaises(ValueError):
            soundtrack.require_mix(self.root)
        self.assertEqual("blocked",soundtrack.status(self.root)["timeline"]["status"])

    def test_series_copy_is_explicit_and_reusable_independent_of_source_mutation(self):
        with tempfile.TemporaryDirectory() as t:
            series=Path(t).resolve()/"projects/comic/series"
            (series/"audio").mkdir(parents=True)
            original=fixture(4,1000)
            path=series/"audio/theme.wav";path.write_bytes(original)
            sha=storage.sha(original)
            for episode in ("ep1","ep2"):
                root=series/episode;root.mkdir()
                project(root)
                with self.assertRaises(ValueError):
                    soundtrack.import_asset(root,"theme","audio/theme.wav",sha,series=True)
                row=soundtrack.import_asset(root,"theme","audio/theme.wav",sha,series=True,authorized=True)
                self.assertEqual("authorized-series-copy",row["source"]["kind"])
                soundtrack.approve_asset(root,"theme",sha)
            path.write_bytes(fixture(4,2000))
            for episode in ("ep1","ep2"):
                root=series/episode
                self.assertEqual(sha,soundtrack.status(root)["assets"][0]["sha256"])
                with self.assertRaises((ValueError,OSError)):
                    soundtrack.import_asset(root,"theme","../audio/theme.wav",sha,series=True,authorized=True)
                with self.assertRaises(ValueError):
                    soundtrack.import_asset(root,"theme","audio/theme.wav",sha,series=True,authorized=True)

    def test_invalid_cue_and_peak_clipping_stop_delivery(self):
        sha=self.asset("loud",30000)
        self.authored([cue("loud","sfx",sha,0,5,shot_id=1)])
        with self.assertRaises(ValueError):
            soundtrack.validate_edit(self.root,self.doc)
        self.authored([cue("loud","bgm",sha,0,4,gain=12)])
        value=soundtrack.plan(self.root)
        soundtrack.approve(self.root,value["plan_id"])
        with self.assertRaisesRegex(ValueError,"过载"):
            soundtrack.mix(self.root,value["plan_id"])
        self.assertFalse((self.root/f"output/soundtrack/mixes/{value['plan_id']}/mix.wav").exists())

    def test_candidate_import_and_explicit_selected_song(self):
        from ai_studio.core.music import import_audio,approve
        raw=fixture(8,1000);sha=storage.sha(raw)
        (self.root/"music.wav").write_bytes(raw)
        candidate=import_audio(self.root,"music.wav",sha,authorized=True,mode="song")
        selected=approve(self.root,candidate["candidate_id"],sha)
        copy=soundtrack.import_candidate(self.root,"opening",candidate["candidate_id"],sha,authorized=True)
        self.assertEqual(copy["source"]["candidate_id"],candidate["candidate_id"])
        soundtrack.approve_asset(self.root,"opening",sha)
        first=cue("opening","op",sha,0,4)
        first["source"]={"selected":True}
        self.authored([first])
        value=soundtrack.plan(self.root)
        self.assertEqual(value["cues"][0]["source"]["approval_id"],selected["approval_id"])
        # Selected song is not accidentally forced to be an instrumental BGM
        # in explicit Cue mode, and the old global BGM branch is disabled.
        from ai_studio.core.asset_tasks.flows.intent import flow_intent
        self.assertIsNone(flow_intent(self.doc,self.root)["background_music"])
        self.assertTrue(flow_intent(self.doc,self.root)["formal_ready"])

    def test_actual_director_delivery_consumes_explicit_mix_across_phase_change(self):
        # Reuse existing synthetic visual fixture helpers, not user projects
        # or trained GPU models. Real FFmpeg assembles the final MP4.
        from tests.integration import test_director_011_delivery as delivery
        harness=delivery.DirectorEndToEnd()
        harness.setUp()
        self.addCleanup(harness.doCleanups)
        wav=fixture(2,3000)
        bgm=fixture(4,2000)
        (harness.root/"voice.wav").write_bytes(wav)
        (harness.root/"theme.wav").write_bytes(bgm)
        sha=storage.sha(bgm)
        shot=harness.shot(1) | {"narration":"虚构的测试旁白","speaker":"旁白",
            "production":{"dialogue":{"mode":"voiceover","speaker":"旁白","mouth_visible":False,
              "audio":{"path":"voice.wav","sha256":storage.sha(wav),"approved":True,
                       "offset_seconds":0,"duration_seconds":2},
              "windows":[{"start_seconds":.25,"end_seconds":1.5}]}}}
        harness.init("comic",{"title":"Synthetic cue delivery","shots":[shot],
            "production":{"flow":{"scenes":[{"id":"scene","shot_ids":[1]}]},
                          "soundtrack":{"enabled":True,"cues":[cue("theme","theme",sha,0,4)]}}})
        soundtrack.import_asset(harness.root,"theme","theme.wav",sha,authorized=True)
        soundtrack.approve_asset(harness.root,"theme",sha)
        sound=soundtrack.plan(harness.root)
        soundtrack.approve(harness.root,sound["plan_id"])
        mix=soundtrack.mix(harness.root,sound["plan_id"])
        harness.render_stills_then_advance()
        plan,targets=harness.render_videos()
        harness.approve_visuals(plan,targets)
        # Visual phase change must not invalidate a still-identical sound plan.
        self.assertEqual(mix,soundtrack.require_mix(harness.root))
        from ai_studio.core.production import director_compose
        with mock.patch.object(director_compose,"_voice_slot",side_effect=AssertionError("voice duplicated")):
            result=harness.cli("compose",plan["plan_id"],"--selection",delivery.dump(targets),
                               "--destination","output/final-cues.mp4")
        self.assertEqual(result["soundtrack"]["kind"],"approved-soundtrack-mix")
        self.assertEqual(result["soundtrack"]["sha256"],mix["sha256"])
        final=harness.root/result["destination"]
        self.assertEqual(storage.sha(final.read_bytes()),result["sha256"])
        self.assertEqual(result["frames"],96)

    def test_actual_cli_import_approve_plan_mix(self):
        raw=fixture(8,1000);sha=storage.sha(raw)
        (self.root/"cli-fixture.wav").write_bytes(raw)
        def call(*args):
            r=subprocess.run([sys.executable,"-m","ai_studio.cli.soundtrack",str(self.root),*args],
                             cwd=Path(__file__).resolve().parents[2],capture_output=True,encoding="utf-8",
                             env=dict(os.environ,PYTHONIOENCODING="utf-8"),timeout=40)
            self.assertEqual(0,r.returncode,r.stderr or r.stdout[:1024])
            return json.loads(r.stdout)
        row=call("import","cli","cli-fixture.wav",sha,"--confirm-authorized")
        self.assertEqual("candidate",row["status"])
        call("approve-asset","cli",sha)
        self.authored([cue("cli","theme",sha,0,4)])
        plan=call("plan")
        call("approve",plan["plan_id"])
        result=call("mix",plan["plan_id"])
        self.assertEqual("mixed",result["status"])
        self.assertEqual(result["sha256"],storage.sha((self.root/result["path"]).read_bytes()))


if __name__=="__main__":
    unittest.main()
