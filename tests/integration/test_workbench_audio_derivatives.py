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
        with patch("ai_studio.web.jobs.transport.native_loopback_transport", side_effect=AssertionError("offline analysis")):
            result = fx.wait(fx.send("analysis_create", {"transcript":None}, jobs=True, expect=202))
        self.assertEqual(result["state"], "succeeded", result)
        aid = result["result"]["analysis_id"]
        reviewed = fx.snapshot()
        self.assertNotEqual(first["state_revision"], reviewed["state_revision"])
        self.assertEqual(reviewed["music_analysis"]["analyses"][0]["analysis_id"], aid)
        self.assertEqual(reviewed["music"]["selected"]["approval_id"], picked["approval_id"])
        fx.send("analysis_apply", {"analysis_id":aid, "fields":["sections"]})
        updated = fx.snapshot()
        self.assertNotEqual(first["revision"],updated["revision"])
        self.assertTrue(updated["project"]["production"]["flow"]["sections"])
        self.assertEqual(updated["music_timeline"]["status"],"needs_approval")
        fx.send("analysis_apply", {"analysis_id":aid,"fields":["sections"]},expect=400)

    def test_ace_lora_recipe_requires_exact_route_permissions_and_explicit_detach(self):
        fx = self.fx
        adapter = {"name":"authorized-generic.safetensors","sha256":"a"*64,"strength":0.5,
                   "base_route":"ace-step-turbo","authorize_original_style":True,"accept_adapter_license":True}
        edit = {"route_id":"ace-step-turbo","mode":"song","fields":{"lora":adapter}}
        fx.send("edit_music_recipe", edit | {"fields":{"lora":adapter | {"accept_adapter_license":False}}}, expect=400)
        fx.send("edit_music_recipe",edit)
        self.assertEqual(fx.snapshot()["project"]["music"]["lora"], adapter)
        fx.send("edit_music_recipe", edit | {"route_id":"ace-music-flash","fields":{"tags":"neutral texture"}}, expect=400)
        fx.send("edit_music_recipe",edit | {"fields":{"lora":None}})
        self.assertNotIn("lora",fx.snapshot()["project"]["music"])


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
                def action(kind,fields,*,jobs=False,expected=200):
                    snap=snapshot()
                    from ai_studio.web.actions.legacy import execute_action
                    from ai_studio.web.jobs.legacy import LegacyJobManager
                    execute = LegacyJobManager().start if jobs else execute_action
                    return execute(path, {"type":kind,"revision":snap["revision"],
                                          **({"state_revision":snap["state_revision"]} if jobs else {}),**fields})
                available=client.get("/api/soundtrack/series",params=params).json()
                self.assertEqual([row["path"] for row in available["audio"]],["audio/theme.wav"])
                source=client.get("/api/soundtrack/series-source",params=params | {"path":"audio/theme.wav"}).json()
                episode=client.get("/api/music/source",params=params | {"path":"audio/theme.wav"}).json()
                self.assertNotEqual(source["sha256"],episode["sha256"])
                self.assertEqual(client.get("/api/soundtrack/series-source",params=params | {"path":"../theme.wav"}).status_code,400)
                preview_audio=client.get("/api/soundtrack/series-media",params=params | {"path":"audio/theme.wav","sha256":source["sha256"]},headers={"Range":"bytes=0-11"})
                self.assertEqual(preview_audio.status_code,206)
                imported=action("soundtrack_import_asset",{"asset_id":"theme","path":"audio/theme.wav","sha256":source["sha256"],"authorized":True,"series":True})
                self.assertEqual(imported["status"],"candidate")
                self.assertEqual(imported["source"]["kind"],"authorized-series-copy")
                self.assertEqual(imported["sha256"],source["sha256"])
                self.assertEqual(client.get("/api/media",params=params | {"path":imported["path"]}).status_code,404)
                self.assertEqual(client.get("/api/media",params=params | {"path":imported["path"],"sha256":source["sha256"]},headers={"Range":"bytes=0-11"}).status_code,206)
                action("soundtrack_approve_asset",{"asset_id":"theme","sha256":source["sha256"]})
                cue={"id":"intro","role":"op","source":{"asset_id":"theme","sha256":source["sha256"]},
                     "start_seconds":0,"end_seconds":4,"offset_seconds":0,"gain_db":-12,
                     "fade_in_seconds":0.2,"fade_out_seconds":0.2}
                action("edit_soundtrack",{"settings":{"enabled":True,"duck_db":-12,"dialogue_gain_db":0,
                    "master_gain_db":-3,"cues":[cue]}})
                timeline=snapshot()["soundtrack"]["timeline"]
                self.assertEqual(timeline["status"],"needs_approval",timeline)
                action("soundtrack_approve",{"plan_id":timeline["plan_id"]})
                with patch("ai_studio.web.jobs.transport.native_loopback_transport",side_effect=AssertionError("offline cue mix")):
                    ack=action("soundtrack_mix",{"plan_id":timeline["plan_id"]},jobs=True,expected=202)
                    for _ in range(300):
                        job=next(r for r in client.get("/api/jobs",params=params).json()["jobs"] if r["job_id"]==ack["job_id"])
                        if job["state"] != "running":break
                        time.sleep(.02)
                self.assertEqual(job["state"],"succeeded",job)
                mixed=snapshot()["soundtrack"]["timeline"]
                self.assertEqual(mixed["status"],"mixed")
                self.assertEqual(mixed["mix"]["duration_seconds"],4)
                self.assertEqual(client.get("/api/media",params=params | {"path":mixed["mix"]["path"],"sha256":mixed["mix"]["sha256"]},headers={"Range":"bytes=0-11"}).status_code,206)


@unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "local media tools")
class WebPostprocessTests(unittest.TestCase):
    def test_preview_then_real_offline_derivative(self):
        from tests.integration import test_postprocess_011 as fixture
        from ai_studio.web.actions.legacy import execute_action
        from ai_studio.web.jobs.legacy import LegacyJobManager
        from ai_studio.web.reads.model import project_snapshot

        fx=fixture.PostprocessTests()
        fx.setUp();self.addCleanup(fx.doCleanups)
        start=project_snapshot(fx.root)
        params={"export_id":fx.export_id,"profile":"source","fps":48,"method":"motion","destination":"output/web-motion.mp4"}
        preview=execute_action(fx.root,{"type":"postprocess_plan","revision":start["revision"],**params})
        self.assertEqual(preview["status"],"ready")
        self.assertFalse((fx.root/params["destination"]).exists())
        from ai_studio.web.jobs.manager import status as job_status
        manager=LegacyJobManager()
        latest=project_snapshot(fx.root)
        with patch("ai_studio.web.jobs.transport.native_loopback_transport",side_effect=AssertionError("offline postprocess")):
            ack=manager.start(fx.root,{"type":"postprocess_render","revision":latest["revision"],
                "state_revision":latest["state_revision"],"plan_id":preview["plan_id"],**params})
            for _ in range(500):
                job=next(row for row in job_status(fx.root) if row["job_id"]==ack["job_id"])
                if job["state"]!="running":break
                time.sleep(.05)
        self.assertEqual(job["state"],"succeeded",job)
        self.assertEqual(job["result"]["destination"],params["destination"])
        self.assertEqual(hashlib.sha256((fx.root/"output/master.mp4").read_bytes()).hexdigest(),fx.source_hash)
        after=project_snapshot(fx.root)
        self.assertEqual(after["postprocess"]["derivatives"][0]["frames"],384)
        self.assertNotEqual(after["state_revision"],start["state_revision"])
