"""Real workbench API against native synthetic music, timeline, and receipt paths."""
from __future__ import annotations

import importlib.util
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch
import wave

try:
    from fastapi.testclient import TestClient
    from ai_studio.web.app import create_app
    HAVE_WEB = importlib.util.find_spec("httpx") is not None
except ImportError:
    HAVE_WEB = False

from ai_studio.core import music
from ai_studio.core.music_timeline import approve_timeline
from ai_studio.core.music.config import intent
from tests.unit import test_music_candidates as music_fixture


@unittest.skipUnless(HAVE_WEB and shutil.which("ffprobe"), "requires optional web and ffprobe")
class WorkbenchMusicTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name) / "projects"
        self.project = "mv/节拍"
        self.path = self.root / self.project
        (self.path / "audio").mkdir(parents=True)
        self.doc = music_fixture._project()
        self.doc["music"]["duration"] = 12
        self.doc.update(shots=[{"shot_id": 1, "duration": 6, "keyframe_t2i_prompt": "Garden"},
                               {"shot_id": 2, "duration": 6, "keyframe_t2i_prompt": "Leaves"}],
                        production={"enabled": True, "kind": "mv",
                                    "director": {"schema_version": 1, "phase": "stills",
                                                 "video_workflow": "h3-director-i2v"},
                                    "flow": {"enabled": True, "mode": "mv", "sections": []},
                                    "timeline": {"mode": "music", "markers": [], "phrases": [], "captions": []}})
        self.path.joinpath("project.json").write_text(json.dumps(self.doc, ensure_ascii=False), encoding="utf-8")
        self.client = TestClient(create_app(self.root), base_url="http://127.0.0.1", client=("127.0.0.1", 50001))
        self.addCleanup(self.client.close)
        self.headers = {"Origin": "http://127.0.0.1",
                        "X-Studio-Token": self.client.get("/api/session").json()["token"]}

    def get(self, route, **fields):
        return self.client.get(route, params={"project":self.project, **fields})

    def snapshot(self):
        result = self.get("/api/project")
        self.assertEqual(result.status_code, 200, result.text)
        return result.json()


    def import_file(self, name, amplitude):
        rel = f"audio/{name}.wav"
        p = self.path / rel
        with wave.open(str(p), "wb") as wav:
            wav.setparams((1, 2, 8000, 0, "NONE", "not compressed"))
            wav.writeframes(amplitude.to_bytes(2, "little", signed=True) * 96000)
        exact = self.get("/api/music/source", path=rel)
        self.assertEqual(exact.status_code, 200, exact.text)
        row = music.import_audio(self.path, rel, exact.json()["sha256"], authorized=True, mode="song")
        self.assertEqual(row["state"], "ready")
        return row

    def lock(self, ready, old=None, expect=200):
        if expect != 200:
            with self.assertRaises(ValueError):
                music.approve(self.path, ready["candidate_id"], ready["sha256"], replace=old is not None, expected_approval_id=old)
            return
        return music.approve(self.path, ready["candidate_id"], ready["sha256"], replace=old is not None, expected_approval_id=old)

    def test_import_digest_approval_timeline_and_replacement(self):
        initial = self.snapshot()
        self.assertIsNone(initial["music"]["selected"])
        self.assertFalse((self.path / "output").exists(), "reads must not create project state")
        a = self.import_file("A", 0)
        pending = self.snapshot()
        self.assertNotEqual(initial["state_revision"], pending["state_revision"])
        self.assertEqual("review_music_candidate", pending["next_actions"][0]["action"])
        self.assertIsNone(pending["music"]["selected"], "import does not approve")
        media = {"project": self.project, "path": a["relpath"], "sha256": a["sha256"]}
        self.assertEqual(self.get("/api/media", path=a["relpath"]).status_code, 404)
        part = self.client.get("/api/media", headers={"Range":"bytes=0-11"}, params=media)
        self.assertEqual(part.status_code, 206)
        self.assertEqual(part.content[:4], b"RIFF")
        self.assertEqual(part.content[8:12], b"WAVE")
        fake_path = self.path / "output/music/candidates" / ("0" * 32 + ".wav")
        fake_path.write_bytes((self.path / a["relpath"]).read_bytes())
        self.assertEqual(self.get("/api/media", path=fake_path.relative_to(self.path).as_posix(),
                                  sha256=a["sha256"]).status_code, 404)
        locked = self.lock(a)
        draft_fields = {
            "sections":[{"id":"intro", "start_seconds":0, "end_seconds":12}],
            "phrases":[{"id":"pulse", "start_seconds":1, "end_seconds":9}],
            "markers":[{"time":4, "label":"词外拍点", "kind":"beat"}],
            "captions":[{"start_seconds":1, "end_seconds":2, "text":"一"},
                        {"start_seconds":3, "end_seconds":4, "text":"二"},
                        {"start_seconds":8, "end_seconds":10, "text":"三"}],
            "shot_durations":{"1":5, "2":7},
        }
        self.doc["production"]["flow"]["sections"] = draft_fields["sections"]
        self.doc["production"]["timeline"].update({key:draft_fields[key] for key in ("phrases","markers","captions")})
        self.doc["shots"][0]["duration"] = 5
        self.doc["shots"][1]["duration"] = 7
        (self.path/"project.json").write_text(json.dumps(self.doc),encoding="utf-8")
        snap = self.snapshot()
        t = snap["music_timeline"]["timeline"]
        self.assertEqual(snap["music_timeline"]["status"], "needs_approval")
        self.assertEqual(len(t["shots"]), 2)
        self.assertEqual(len(t["captions"]), 3)
        self.assertEqual(t["shots"][1]["start_frame"], 120)
        approve_timeline(self.path,t["timeline_id"])
        approved = self.snapshot()
        self.assertEqual(approved["music_timeline"]["status"], "approved")
        self.assertNotEqual(snap["observation_revision"], approved["observation_revision"])
        wait = subprocess.run([sys.executable, "-m", "ai_studio.cli.workbench_status", str(self.path), "wait",
                               "--since", snap["state_revision"], "--timeout", "0"],
                              capture_output=True, text=True, timeout=10, check=True)
        self.assertEqual(json.loads(wait.stdout)["status"], "changed")
        b = self.import_file("B", 1)
        self.lock(b, expect=400)
        new = self.lock(b, old=locked["approval_id"])
        self.assertNotEqual(locked["approval_id"], new["approval_id"])
        replaced = self.snapshot()
        self.assertEqual(replaced["music_timeline"]["status"], "needs_approval")
        self.assertNotEqual(replaced["music_timeline"]["timeline"]["timeline_id"], t["timeline_id"])
        with self.assertRaises(ValueError):
            approve_timeline(self.path,t["timeline_id"])

    def test_path_digest_rights_and_request_validation_precede_any_write(self):
        p = self.path / "audio/valid.wav"
        actual = music_fixture._wav(p, duration=12)
        self.assertEqual(self.get("/api/music/source", path="../outside.wav").status_code, 400)
        for digest, authorized in ((actual,False),("0"*64,True)):
            with self.assertRaises(ValueError):
                music.import_audio(self.path,"audio/valid.wav",digest,authorized=authorized,mode="song")
        self.assertEqual(self.get("/api/jobs").json()["jobs"], [])
        self.assertEqual(self.snapshot()["music"]["candidates"], [])


@unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "requires media fixture tools")
class WorkbenchDirectorRouteTest(unittest.TestCase):
    def test_pika_native_render_recover_visible_in_workbench(self):
        from ai_studio.core.comfy.runner import video_dialogue as packet
        from tests.integration import test_director_011_delivery as fixture
        from ai_studio.web.jobs.next_actions import next_actions
        from ai_studio.web.reads.model import project_snapshot

        fx = fixture.DirectorEndToEnd()
        fx.setUp()
        self.addCleanup(fx.doCleanups)
        wav = fx.audio("scene.wav", 4)
        shot = fx.shot(1) | {"cast":["mira"], "narration":"示例台词", "lip_sync":True,
                             "production":{"workflow":"qwen-ref-1-research",
                                "assets":{"characters":{"mira":{"view":"front"}}},
                                "dialogue":{"mode":"dialogue","speaker":"mira","mouth_visible":True,
                                    "audio":{"path":wav.name,"sha256":fixture.bytes_sha(wav),"approved":True,
                                        "offset_seconds":0,"duration_seconds":3.5},
                                    "windows":[{"start_seconds":0.25,"end_seconds":3.0}]}}}
        ref = fx.root / "ref.png"
        ref.write_bytes(fx.png.getvalue())
        fx.init("comic", {"title":"Test Pika", "h3_backend":"pika",
                          "production":{"director":{"qwen_research_only":True},
                                        "flow":{"scenes":[{"id":"s","shot_ids":[1]}]}},
                          "visual_assets":{"characters":{"mira":{"references":[
                            {"path":"ref.png","view":"front","approved":True,"sha256":fixture.bytes_sha(ref)}]}}},
                          "shots":[shot]})
        still = fx.plan_and_approve()
        stills = fx.fake("workflows/production_qwen_ref_api.json")
        with patch("ai_studio.core.production.routing.LocalVisualClient", return_value=stills):
            first = fx.cli("render", 1, still["plan_id"])
        fx.cli("advance", still["plan_id"], "--selection", json.dumps({"1":first["attempt_id"]}))
        plan = fx.plan_and_approve()
        pid = plan["plan_id"]
        snapshot = project_snapshot(fx.root)
        self.assertEqual(snapshot["production"]["shots"][0]["render_mode"], "pika-dialogue-take")
        self.assertTrue(snapshot["production"]["shots"][0]["director_source_bound"])
        advice = next_actions(snapshot, fx.root)
        self.assertTrue(any(a["action"] == "render_approved_shot" and a.get("shot_id") == 1 for a in advice), advice)
        take = fx.cli("take-plan", 1)
        clip = fx.old_video_fixture(take["render_frames"]).read_bytes()
        target, remote = fx.root / "comfy-input", fx.root / "comfy-output"
        target.mkdir(); remote.mkdir()
        graph = json.loads(packet._LANDSCAPE.read_bytes())
        service = fixture.FakeComfy(graph, fx.png.getvalue(), clip)
        with (patch("ai_studio.core.comfy.client.input_dir", return_value=target),
              patch("ai_studio.core.comfy.client.output_dir", return_value=remote),
              patch("ai_studio.core.comfy.client.endpoint", return_value="http://127.0.0.1:8188"),
              patch("ai_studio.core.comfy.client.object_info", return_value=fixture._caps(graph)),
              patch("ai_studio.core.production.routing.LocalVisualClient", return_value=service),
              patch("ai_studio.web.jobs.progress.verified_queue_progress", return_value={})):
            with patch.object(service, "wait", side_effect=OSError("synthetic lost reply after submission")):
                accepted = fx.cli("render", 1, pid, success=False)
            self.assertEqual(accepted["status"], "submitted", accepted)
            self.assertEqual(len(service.jobs), 1)
            pending = project_snapshot(fx.root)
            self.assertTrue(pending["production"]["shots"][0]["recoverable"], pending["production"])
            actionable = next_actions(pending, fx.root)
            self.assertTrue(any(a["action"] == "recover_attempt" for a in actionable), actionable)
            class History:
                def lookup(self, job):
                    return service.wait(job)
                def read_output(self, entry):
                    return clip
            with patch("ai_studio.core.production.durable.HistoryClient", History):
                recovered = fx.cli("recover", 1, accepted["attempt_id"], pid)
            self.assertEqual(recovered["status"], "rendered", recovered)
            self.assertEqual(len(service.jobs),1)
