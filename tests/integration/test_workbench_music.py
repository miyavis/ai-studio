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

from ai_studio.core.music import graphs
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

    def send(self, kind, fields, *, jobs=False, expect=200, **overrides):
        snap = self.snapshot()
        action = {"type": kind, "revision": snap["revision"], **fields, **overrides}
        if jobs:
            action["state_revision"] = snap["state_revision"]
        from ai_studio.web.actions import legacy
        from ai_studio.web.jobs.legacy import LegacyJobManager
        execute = LegacyJobManager().start if jobs else legacy.execute_action
        if expect in (400, 409):
            with self.assertRaises((ValueError, RuntimeError)) as caught:
                execute(self.path, action)
            conflict = isinstance(caught.exception, legacy.ActionConflict) or "conflict" in str(caught.exception).lower()
            self.assertEqual(expect, 409 if conflict else 400)
            return
        return execute(self.path, action)

    def import_file(self, name, amplitude):
        rel = f"audio/{name}.wav"
        p = self.path / rel
        with wave.open(str(p), "wb") as wav:
            wav.setparams((1, 2, 8000, 0, "NONE", "not compressed"))
            wav.writeframes(amplitude.to_bytes(2, "little", signed=True) * 96000)
        exact = self.get("/api/music/source", path=rel)
        self.assertEqual(exact.status_code, 200, exact.text)
        row = self.send("music_import", {"path":rel, "sha256":exact.json()["sha256"],
                                         "mode":"song", "authorized":True})
        self.assertEqual(row["state"], "ready")
        return row

    def lock(self, ready, old=None, expect=200):
        return self.send("music_approve", {"candidate_id":ready["candidate_id"], "sha256":ready["sha256"],
                         "replace":old is not None, "expected_approval_id":old}, expect=expect)

    def test_import_digest_approval_timeline_cas_and_replacement(self):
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
        self.send("edit_music_timeline", {"fields":draft_fields, "approval_id":locked["approval_id"]},
                  revision="0" * 64, expect=409)
        self.send("edit_music_timeline", {"fields":draft_fields, "approval_id":locked["approval_id"]})
        snap = self.snapshot()
        t = snap["music_timeline"]["timeline"]
        self.assertEqual(snap["music_timeline"]["status"], "needs_approval")
        self.assertEqual(len(t["shots"]), 2)
        self.assertEqual(len(t["captions"]), 3)
        self.assertEqual(t["shots"][1]["start_frame"], 120)
        self.send("music_timeline_approve", {"timeline_id":t["timeline_id"]})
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
        self.send("music_timeline_approve", {"timeline_id":t["timeline_id"]}, expect=400)
        self.send("edit_music_timeline", {"fields":draft_fields, "approval_id":locked["approval_id"]}, expect=409)

    def test_path_digest_rights_and_request_validation_precede_any_write(self):
        p = self.path / "audio/valid.wav"
        actual = music_fixture._wav(p, duration=12)
        self.assertEqual(self.get("/api/music/source", path="../outside.wav").status_code, 400)
        self.send("music_import", {"path":"audio/valid.wav","sha256":actual,"mode":"song","authorized":False}, expect=400)
        self.send("music_import", {"path":"audio/valid.wav","sha256":"0"*64,"mode":"song","authorized":True}, expect=409)
        self.send("music_render", {"route_id":"ace-step-turbo","mode":"song","seed":1,
                                  "confirm_original":True,"accept_license":False}, jobs=True, expect=400)
        self.send("quality_render_images", {"mode":"mv"}, jobs=True, expect=400)
        self.assertEqual(self.get("/api/jobs").json()["jobs"], [])
        self.assertEqual(self.snapshot()["music"]["candidates"], [])

    def wait(self, job):
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            rows = self.get("/api/jobs").json()["jobs"]
            row = next(r for r in rows if r["job_id"] == job["job_id"])
            if row["state"] != "running":
                return row
            time.sleep(0.03)
        self.fail("workbench fixture job did not finish")

    def test_director_compose_job_owns_project_claim_and_catches_lost_revision(self):
        from ai_studio.core.asset_tasks.ledger import storage
        from ai_studio.web.jobs.records import PROJECT_CLAIM

        pid, aid = "3" * 64, "4" * 32
        fields = {"plan_id":pid, "selection":{"1":aid,"2":aid}, "destination":"output/正式成片.mp4"}
        import threading
        mutation_checked = threading.Event()
        mutate = False
        called = []

        def compose(project, plan, selection, destination, *, _project_claim_held, guard_external):
            self.assertTrue(_project_claim_held)
            self.assertEqual((project, plan, selection, destination),
                             (self.path, pid, fields["selection"], fields["destination"]))
            with storage.claim(project, PROJECT_CLAIM, create=False) as acquired:
                self.assertFalse(acquired, "the Web worker must hold the native project lock")
            guard_external()
            called.append(plan)
            if mutate:
                # Simulate an external editor's atomic save, not a transient
                # empty/truncated file during the status poll.
                staged = project / ".external-editor.tmp"
                staged.write_text(json.dumps(self.doc | {"title":"changed"}), "utf-8")
                staged.replace(project / "project.json")
                try:
                    guard_external()
                finally:
                    mutation_checked.set()
            else:
                guard_external()
            return {"status":"composed", "destination":destination}

        with patch("ai_studio.core.production.director_compose.compose", side_effect=compose), \
             patch("ai_studio.web.jobs.transport.native_loopback_transport", side_effect=AssertionError("not a GPU job")):
            accepted = self.wait(self.send("director_compose", fields, jobs=True, expect=202))
            self.assertEqual(accepted["state"], "succeeded", accepted)
            self.assertEqual(accepted["result"]["destination"], fields["destination"])
            mutate = True
            stale_job = self.send("director_compose", fields, jobs=True, expect=202)
            self.assertTrue(mutation_checked.wait(5), "external edit reached actual revision guard")
            stale = self.wait(stale_job)
            self.assertEqual(stale["state"], "blocked", stale)
            self.assertEqual(stale["error"]["code"], "stale_revision")
        self.assertEqual(called, [pid, pid])

    @unittest.skipUnless(shutil.which("ffmpeg"), "requires ffmpeg for synthetic fixture")
    def test_native_music_preflight_and_one_post_recovery_receipts(self):
        wav, flac = self.path / "silence.wav", self.path / "silence.flac"
        music_fixture._wav(wav, duration=12)
        subprocess.run(["ffmpeg", "-v", "error", "-i", str(wav), str(flac)], check=True, timeout=10)
        route = "ace-step-turbo"
        compiled = graphs.compile_graph(intent(self.doc, route, "song"), 12, "fixture")
        api = music_fixture.FakeComfy(compiled, flac.read_bytes())
        api.hold = True
        fields = {"route_id":route, "mode":"song", "seed":12}
        with patch("ai_studio.core.music.comfy_api.LocalMusicClient", return_value=api):
            pre = self.wait(self.send("music_preflight", fields, jobs=True, expect=202))
            self.assertEqual(pre["state"], "succeeded", pre)
            self.assertEqual(pre["result"]["route_id"], route)
            self.assertFalse(api.posts)
            job = self.wait(self.send("music_render", {**fields,"confirm_original":True,"accept_license":True},
                                      jobs=True, expect=202))
            self.assertEqual(job["state"], "submitted", job)
            cid = job["result"]["candidate_id"]
            self.assertEqual(len(api.posts), 1)
            self.assertIsNone(self.snapshot()["music"]["selected"])
            self.send("edit_music_recipe", {"route_id":route, "mode":"song",
                                            "fields":{"tags":"muted chamber texture"}})
            self.assertTrue(next(row for row in self.snapshot()["music"]["candidates"]
                                 if row["candidate_id"] == cid)["stale"])
            recovered = self.wait(self.send("music_recover", {"candidate_id":cid}, jobs=True, expect=202))
            self.assertEqual(recovered["state"], "succeeded", recovered)
            self.assertEqual(len(api.posts), 1)
            old_candidate = next(row for row in self.snapshot()["music"]["candidates"]
                                 if row["candidate_id"] == cid)
            self.lock(old_candidate, expect=400)
            api.disconnected = True
            uncertain = self.wait(self.send("music_render", {**fields, "seed":13, "confirm_original":True,
                                                              "accept_license":True}, jobs=True, expect=202))
            self.assertEqual(uncertain["state"],"uncertain",uncertain)
            pending = next(row for row in self.snapshot()["music"]["candidates"] if row["state"] == "unconfirmed")
            self.assertEqual(len(api.posts), 2)
            found = self.wait(self.send("music_recover", {"candidate_id":pending["candidate_id"]},
                                        jobs=True, expect=202))
            self.assertEqual(found["state"],"succeeded",found)
            self.assertEqual(len(api.posts), 2, "uncertain recovery must never submit a replacement")
        snap = self.snapshot()
        self.assertTrue(any(row["candidate_id"] == cid and row["state"] == "ready"
                            for row in snap["music"]["candidates"]))
        self.assertIsNone(snap["music"]["selected"])

    @unittest.skipUnless(shutil.which("ffmpeg"), "requires ffmpeg for synthetic fixture")
    def test_manual_end_requires_exact_pending_receipt_and_is_local_only(self):
        wav, flac = self.path / "empty.wav", self.path / "empty.flac"
        music_fixture._wav(wav, duration=12)
        subprocess.run(["ffmpeg", "-v", "error", "-i", str(wav), str(flac)], check=True, timeout=10)
        route = "ace-step-turbo"
        compiled = graphs.compile_graph(intent(self.doc, route, "song"), 12, "fixture")
        api = music_fixture.FakeComfy(compiled, flac.read_bytes())
        api.disconnected = True
        fields = {"route_id": route, "mode": "song", "seed": 12,
                  "confirm_original": True, "accept_license": True}
        with patch("ai_studio.core.music.comfy_api.LocalMusicClient", return_value=api):
            job = self.wait(self.send("music_render", fields, jobs=True, expect=202))
            self.assertEqual(job["state"], "uncertain")
            api.result.clear()
        self.assertEqual(len(api.posts), 1)
        uncertain = next(row for row in self.snapshot()["music"]["candidates"] if row["state"] == "unconfirmed")
        request = {k:uncertain[k] for k in ("candidate_id", "pending_sha256")} | {
            "checked_queue_history": True, "reason": "人工核对原历史与队列，未发现作业"}
        with patch("ai_studio.core.music.comfy_api.LocalMusicClient", side_effect=AssertionError("cannot contact ComfyUI")):
            self.send("music_abandon", request | {"checked_queue_history":False}, expect=400)
            self.send("music_abandon", request | {"pending_sha256":"0"*64}, expect=400)
            ended = self.send("music_abandon", request)
        self.assertEqual(ended["state"], "abandoned")
        self.assertEqual(len(api.posts), 1)
        snap = self.snapshot()
        self.assertIsNone(snap["music"]["selected"])
        self.assertEqual(snap["music"]["candidates"][0]["state"], "abandoned")


@unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "requires media fixture tools")
class WorkbenchDirectorRouteTest(unittest.TestCase):
    def test_pika_approved_web_render_recover_and_actual_review_evidence(self):
        from ai_studio.core.comfy.runner import video_dialogue as packet
        from tests.integration import test_director_011_delivery as fixture
        from ai_studio.web.jobs.legacy import LegacyJobManager
        from ai_studio.web.jobs.next_actions import next_actions
        from ai_studio.web.reads.model import project_snapshot
        from ai_studio.web.actions.evidence import production_evidence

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
        evidence = production_evidence(fx.root, pid, snapshot["revision"])
        media_ids = {(item["kind"],item["path"]) for item in evidence["media"]}
        self.assertIn(("image",first["artifact"]["path"]), media_ids)
        self.assertIn(("audio","scene.wav"), media_ids)

        take = fx.cli("take-plan", 1)
        clip = fx.old_video_fixture(take["render_frames"]).read_bytes()
        target, remote = fx.root / "comfy-input", fx.root / "comfy-output"
        target.mkdir(); remote.mkdir()
        graph = json.loads(packet._LANDSCAPE.read_bytes())
        # The actual strict worker now consumes the bound client's capabilities,
        # instead of bypassing the Workbench guard via direct object_info.
        service = fixture.FakeComfy(graph, fx.png.getvalue(), clip)
        from ai_studio.web.jobs.manager import status as job_status
        manager = LegacyJobManager()

        def run(kind, **fields):
            latest = project_snapshot(fx.root)
            ack = manager.start(fx.root, {"type":kind, "revision":latest["revision"],
                "state_revision":latest["state_revision"], **fields})
            for _ in range(500):
                job = next(row for row in job_status(fx.root) if row["job_id"] == ack["job_id"])
                if job["state"] != "running":
                    return job
                time.sleep(0.02)
            self.fail("Web director job did not terminate")

        with (patch("ai_studio.core.comfy.client.input_dir", return_value=target),
              patch("ai_studio.core.comfy.client.output_dir", return_value=remote),
              patch("ai_studio.core.comfy.client.endpoint", return_value="http://127.0.0.1:8188"),
              patch("ai_studio.core.comfy.client.object_info", return_value=fixture._caps(graph)),
              patch("ai_studio.core.production.routing.LocalVisualClient", return_value=service),
              patch("ai_studio.web.jobs.progress.verified_queue_progress", return_value={})):
            with patch.object(service, "wait", side_effect=OSError("synthetic lost reply after submission")):
                accepted = run("production_render", shot_id=1, plan_id=pid)
            self.assertEqual(accepted["state"], "submitted", accepted)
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
                recovered = run("production_recover", shot_id=1, plan_id=pid,
                                attempt_id=accepted["result"]["attempt_id"])
            self.assertEqual(recovered["state"], "succeeded", recovered)
            self.assertEqual(len(service.jobs),1)
