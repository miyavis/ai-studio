"""Second stage Web paths using authorized synthetic local audio and video-only fixtures."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import shutil
import tempfile
import time
import unittest
from unittest.mock import patch
import wave

from tests.integration import test_workbench_music as music_web


@unittest.skipUnless(music_web.HAVE_WEB and shutil.which("ffmpeg") and shutil.which("ffprobe"), "optional local media tools")
class WebAnalysisLoraTests(unittest.TestCase):
    def setUp(self):
        self.fx = music_web.WorkbenchMusicTest()
        self.fx.setUp()
        self.addCleanup(self.fx.doCleanups)

    def test_locked_analysis_apply_preserves_editorial_and_never_auto_approves(self):
        fx = self.fx
        picked = fx.lock(fx.import_file("silence", 0))
        first = fx.snapshot()
        from ai_studio.core.music_analysis import analyze, apply_analysis
        result = analyze(fx.path, expected_revision=first["revision"])
        aid = result["analysis_id"]
        reviewed = fx.snapshot()
        self.assertNotEqual(first["state_revision"], reviewed["state_revision"])
        self.assertEqual(reviewed["music_analysis"]["analyses"][0]["analysis_id"], aid)
        self.assertEqual(reviewed["music"]["selected"]["approval_id"], picked["approval_id"])
        apply_analysis(fx.path,aid,reviewed["revision"],fields=["sections"])
        updated = fx.snapshot()
        self.assertNotEqual(first["revision"],updated["revision"])
        self.assertTrue(updated["project"]["production"]["flow"]["sections"])
        self.assertEqual(updated["music_timeline"]["status"],"needs_approval")
        with self.assertRaises(ValueError):
            apply_analysis(fx.path,aid,updated["revision"],fields=["sections"])


@unittest.skipUnless(music_web.HAVE_WEB and shutil.which("ffmpeg") and shutil.which("ffprobe"), "optional local media tools")
class SeriesCueWebTests(unittest.TestCase):
    def test_series_digest_preview_import_cue_approve_mix(self):
        from fastapi.testclient import TestClient
        from ai_studio.web.app import create_app
        from ai_studio.core.project.director_init import initialize

        with tempfile.TemporaryDirectory() as tmp:
            base=Path(tmp)/"projects"
            series=base/"comic"/"Series"
            path=series/"Ep01"
            (path/"audio").mkdir(parents=True)
            (series/"audio").mkdir()
            for folder,amplitude in ((path/"audio",1),(series/"audio",0)):
                with wave.open(str(folder/"theme.wav"),"wb") as f:
                    f.setparams((1,2,8000,0,"NONE","not compressed"))
                    f.writeframes(amplitude.to_bytes(2,"little",signed=True)*32000)
            doc={"title":"Fixture ep","shots":[{"shot_id":1,"duration":4,
                 "keyframe_t2i_prompt":"Garden", "h3_motion_prompt":"Slow camera movement"}],
                 "production":{"flow":{"scenes":[{"id":"scene","shot_ids":[1]}]}}}
            (path/"project.json").write_text(json.dumps(doc),encoding="utf-8")
            preview=initialize(path,"comic")
            initialize(path,"comic",project_revision=preview["project_revision"])
            with TestClient(create_app(base),base_url="http://127.0.0.1",client=("127.0.0.1",50001)) as client:
                pid="comic/Series/Ep01"
                params={"project":pid}
                headers={"Origin":"http://127.0.0.1","X-Studio-Token":client.get("/api/session").json()["token"]}
                def snapshot():return client.get("/api/project",params=params).json()
                from ai_studio.core import soundtrack
                available=client.get("/api/soundtrack/series",params=params).json()
                self.assertEqual([row["path"] for row in available["audio"]],["audio/theme.wav"])
                source=client.get("/api/soundtrack/series-source",params=params | {"path":"audio/theme.wav"}).json()
                episode=client.get("/api/music/source",params=params | {"path":"audio/theme.wav"}).json()
                self.assertNotEqual(source["sha256"],episode["sha256"])
                self.assertEqual(client.get("/api/soundtrack/series-source",params=params | {"path":"../theme.wav"}).status_code,400)
                preview_audio=client.get("/api/soundtrack/series-media",params=params | {"path":"audio/theme.wav","sha256":source["sha256"]},headers={"Range":"bytes=0-11"})
                self.assertEqual(preview_audio.status_code,206)
                imported=soundtrack.import_asset(path,"theme","audio/theme.wav",source["sha256"],authorized=True,series=True)
                self.assertEqual(imported["status"],"candidate")
                self.assertEqual(imported["source"]["kind"],"authorized-series-copy")
                self.assertEqual(imported["sha256"],source["sha256"])
                self.assertEqual(client.get("/api/media",params=params | {"path":imported["path"]}).status_code,404)
                self.assertEqual(client.get("/api/media",params=params | {"path":imported["path"],"sha256":source["sha256"]},headers={"Range":"bytes=0-11"}).status_code,206)
                soundtrack.approve_asset(path,"theme",source["sha256"])
                cue={"id":"intro","role":"op","source":{"asset_id":"theme","sha256":source["sha256"]},
                     "start_seconds":0,"end_seconds":4,"offset_seconds":0,"gain_db":-12,
                     "fade_in_seconds":0.2,"fade_out_seconds":0.2}
                settings={"enabled":True,"duck_db":-12,"dialogue_gain_db":0,
                          "master_gain_db":-3,"cues":[cue]}
                authored=json.loads((path/"project.json").read_bytes())
                authored["production"]["soundtrack"]=settings
                (path/"project.json").write_text(json.dumps(authored), encoding="utf-8")
                timeline=snapshot()["soundtrack"]["timeline"]
                self.assertEqual(timeline["status"],"needs_approval",timeline)
                soundtrack.approve(path,timeline["plan_id"])
                soundtrack.mix(path,timeline["plan_id"])
                mixed=snapshot()["soundtrack"]["timeline"]
                self.assertEqual(mixed["status"],"mixed")
                self.assertEqual(mixed["mix"]["duration_seconds"],4)
                self.assertEqual(client.get("/api/media",params=params | {"path":mixed["mix"]["path"],"sha256":mixed["mix"]["sha256"]},headers={"Range":"bytes=0-11"}).status_code,206)


@unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "local media tools")
class WebPostprocessTests(unittest.TestCase):
    def test_preview_then_real_offline_derivative(self):
        from tests.integration import test_postprocess_011 as fixture
        from ai_studio.core import postprocess
        from ai_studio.web.reads.model import project_snapshot

        fx=fixture.PostprocessTests()
        fx.setUp();self.addCleanup(fx.doCleanups)
        start=project_snapshot(fx.root)
        params={"export_id":fx.export_id,"profile":"source","fps":48,"method":"motion","destination":"output/web-motion.mp4"}
        preview=postprocess.plan(fx.root, **params)
        self.assertEqual(preview["status"],"ready")
        self.assertFalse((fx.root/params["destination"]).exists())
        job=postprocess.render(fx.root,plan_id=preview["plan_id"],**params)
        self.assertEqual(job["status"],"derived",job)
        self.assertEqual(job["destination"],params["destination"])
        self.assertEqual(hashlib.sha256((fx.root/"output/master.mp4").read_bytes()).hexdigest(),fx.source_hash)
        after=project_snapshot(fx.root)
        self.assertEqual(after["postprocess"]["derivatives"][0]["frames"],384)
        self.assertNotEqual(after["state_revision"],start["state_revision"])
