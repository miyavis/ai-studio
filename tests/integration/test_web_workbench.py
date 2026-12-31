"""Integration contract: existing production gates, local API/approval and media."""
from __future__ import annotations

import importlib.util
import json
import shutil
import subprocess
import sys
import hashlib
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

try:
    from fastapi.testclient import TestClient
    from ai_studio.web.app import create_app
    HAVE_WEB = importlib.util.find_spec("httpx") is not None
except ImportError:
    HAVE_WEB = False

from tests.integration import test_asset_commands as fixture


@unittest.skipUnless(HAVE_WEB, "Optional workbench test dependencies not installed")
class WorkbenchHttpTest(unittest.TestCase):
    def setUp(self):
        store = tempfile.TemporaryDirectory()
        self.addCleanup(store.cleanup)
        self.root = Path(store.name) / "projects"
        self.root.mkdir()
        self.comic = self.root / "comic" / "演示" / "第1集"
        self.mv = self.root / "mv" / "测试"
        self.comic.mkdir(parents=True)
        self.mv.mkdir(parents=True)
        (self.mv / "project.json").write_text(json.dumps({
            "title": "Synthetic MV", "music": {"duration": 2, "lyrics": "[Instrumental]"},
            "shots": [{"shot_id": 1, "duration": 2, "keyframe_t2i_prompt": "Garden",
                       "h3_motion_prompt": "Slow camera movement"}]
        }), encoding="utf-8")
        self.fx = fixture.AssetWorkflowTest()
        self.fx.setUp()
        self.addCleanup(self.fx.doCleanups)
        shutil.copytree(self.fx.root, self.comic, dirs_exist_ok=True)
        self.fx.root = self.comic
        self.fx.project["production"]["flow"] = {"enabled": True, "mode": "animation",
                                                    "scenes":[{"id":"one","shot_ids":[1,2,3]}]}
        self.fx.save()
        self.id = "comic/演示/第1集"
        app = create_app(self.root)
        self.client = TestClient(app, base_url="http://127.0.0.1", client=("127.0.0.1", 50000))
        self.addCleanup(self.client.close)

    def snapshot(self):
        response = self.client.get("/api/project", params={"project": self.id})
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()


    def test_outline_and_conditional_observation(self):
        params = {"project": "mv/测试"}
        self.assertEqual(self.client.get("/api/project/outline", params={"project": "../outside"}).status_code, 404)
        outline = self.client.get("/api/project/outline", params=params).json()
        self.assertEqual(outline["project"]["music"]["lyrics"], "[Instrumental]")
        full = self.client.get("/api/project", params=params).json()
        self.assertEqual(outline["revision"], full["revision"])
        preview = {**params, "recent": True}
        with patch("ai_studio.web.reads.model.project_snapshot", side_effect=AssertionError):
            self.assertEqual(self.client.get("/api/project/outline", params=preview).json()["recent"], full)
            self.assertEqual(self.client.get("/api/project", params={**params,"reuse":True}).json(), full)
            self.assertNotIn("recent", self.client.get("/api/project/outline", params=params).json())
        observed = full["observation_revision"]
        query = {**params, "if_observed": observed}
        with patch("ai_studio.web.reads.model.project_snapshot", side_effect=AssertionError):
            result = self.client.get("/api/project", params=query).json()
        self.assertEqual(result, {"unchanged": True, "observation_revision": observed})
        (self.mv / "keyframes").mkdir()
        (self.mv / "keyframes/001.png").write_bytes(self.fx.data)
        self.assertNotIn("recent", self.client.get("/api/project/outline", params=preview).json())
        self.assertNotEqual(self.client.get("/api/project", params={**params,"reuse":True}).json()["observation_revision"], observed)
        updated = self.client.get("/api/project", params=query).json()
        self.assertNotEqual(updated["observation_revision"], observed)
        self.assertEqual(updated["revision"], full["revision"])
        self.assertIn("keyframes/001.png", {m["path"] for m in updated["media"]})
        (self.mv / "project.json").write_text('{"title":"new","shots":[]}', encoding="utf-8")
        self.assertNotIn("recent", self.client.get("/api/project/outline", params=preview).json())

    def test_pika_template_change_invalidates_conditional_and_recent_reads(self):
        from ai_studio.core.comfy.runner import video_dialogue as take

        path = self.mv / "project.json"
        data = json.loads(path.read_bytes())
        data["production"] = {"director":{"phase":"video", "video_workflow":"pika-dialogue-take"}}
        path.write_text(json.dumps(data), encoding="utf8")
        template = self.root / "pika-template-fixture.json"
        original = take._LANDSCAPE_LOWVRAM.read_bytes()
        tampered = original.replace(b'"head_chunks": 8', b'"head_chunks": 4')
        self.assertNotEqual(original, tampered)
        template.write_bytes(original)
        params = {"project":"mv/测试"}
        with patch.object(take, "_LANDSCAPE_LOWVRAM", template):
            full = self.client.get("/api/project", params=params).json()
            stamp = full["observation_revision"]
            query = {**params, "if_observed":stamp}
            preview = {**params, "recent":True}
            self.assertTrue(self.client.get("/api/project", params=query).json()["unchanged"])
            self.assertIn("recent", self.client.get("/api/project/outline", params=preview).json())
            for payload in (tampered, None):
                if payload is None:
                    template.unlink()
                else:
                    template.write_bytes(payload)
                self.assertNotIn("recent", self.client.get("/api/project/outline", params=preview).json())
                updated = self.client.get("/api/project", params=query).json()
                self.assertNotEqual(updated["observation_revision"], stamp)
                self.assertEqual(updated["revision"], full["revision"])
                stamp = updated["observation_revision"]
                query = {**params, "if_observed":stamp}

    def test_read_only_projects_and_protected_media_ranges(self):
        # Only synthetic, in-project media; no generated HTML or JSON is served as executable content.
        (self.comic / "refs").mkdir()
        (self.comic / "refs" / "hero.png").write_bytes(self.fx.data)
        (self.comic / "refs" / "evil.html").write_text("<script>alert(1)</script>")
        before = {p.relative_to(self.root): p.read_bytes() for p in self.root.rglob("*") if p.is_file()}
        response = self.client.get("/api/projects")
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual({x["id"] for x in response.json()["projects"]}, {self.id, "mv/测试"})
        snapshot = self.snapshot()
        self.assertIsInstance(snapshot["state_revision"], str)
        self.assertIn("refs/hero.png", {m["path"] for m in snapshot["media"]})
        after = {p.relative_to(self.root): p.read_bytes() for p in self.root.rglob("*") if p.is_file()}
        self.assertEqual(before, after, "GET requests must not write approval/plan records")
        params = {"project": self.id, "path": "refs/hero.png"}
        r = self.client.get("/api/media", params=params)
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.content, self.fx.data)
        correct = self.client.get("/api/media", params={**params, "sha256": hashlib.sha256(self.fx.data).hexdigest()})
        self.assertEqual(correct.content, self.fx.data)
        self.assertEqual(self.client.get("/api/media", params={**params, "sha256": "0" * 64}).status_code, 409)
        self.assertEqual(r.headers["content-type"], "image/png")
        self.assertEqual(r.headers["x-content-type-options"], "nosniff")
        range_response = self.client.get("/api/media", params=params, headers={"Range": "bytes=0-7"})
        self.assertEqual(range_response.status_code, 206)
        self.assertEqual(range_response.content, self.fx.data[:8])
        self.assertEqual(range_response.headers["content-range"], f"bytes 0-7/{len(self.fx.data)}")
        self.assertEqual(self.client.head("/api/media", params=params).status_code, 200)
        self.assertEqual(self.client.get("/api/media", params=params, headers={"Range": "bytes=999999-"}).status_code, 416)
        for bad in ("refs/evil.html", "project.json", "../project.json", "C:/secret.png", "/etc/passwd"):
            self.assertEqual(self.client.get("/api/media", params={"project":self.id,"path":bad}).status_code, 404, bad)
        self.assertEqual(self.client.get("/api/project", params={"project":"../outside"}).status_code, 404)

    def test_screenplay_is_read_only_and_preserves_full_script(self):
        screenplay = {"title": "第一集剧本", "duration_seconds": 150, "status": "review_required",
                      "shots": [{"number": n, "time": "0–4", "description": f"对白 {n}"} for n in range(1, 31)]}
        self.fx.project["screenplay"] = screenplay
        self.fx.save()
        before = (self.comic / "project.json").read_bytes()
        self.assertEqual(self.snapshot()["project"]["screenplay"], screenplay)
        self.assertEqual((self.comic / "project.json").read_bytes(), before)

    def test_read_only_http_trust_boundary(self):
        payload = {"type":"edit_shot", "revision":self.snapshot()["revision"],
                   "shot_id":1,"fields":{"keyframe_t2i_prompt":"A changed scene"}}
        params = {"project":self.id, "mode":"operator"}
        before = {p.relative_to(self.root): p.read_bytes() for p in self.root.rglob("*") if p.is_file()}
        trusted = {"Origin": "http://127.0.0.1"}
        for endpoint in ("/api/action", "/api/jobs", "/"):
            for method in ("POST", "PUT", "PATCH", "DELETE", "OPTIONS", "TRACE"):
                for headers in ({}, trusted | {"X-Studio-Token":"former-session-token"}):
                    with self.subTest(endpoint=endpoint, method=method, headers=headers):
                        response = self.client.request(method, endpoint, params=params,
                                                       json=payload, headers=headers)
                        self.assertEqual(response.status_code, 405, response.text)
                        self.assertEqual(response.json()["status"], "blocked")
                        self.assertEqual(response.headers["cache-control"], "no-store")
        for headers in ({"Origin":"http://evil.invalid"},
                        {"Host":"attacker.invalid"},
                        {"Host":"127.0.0.1:65536"},
                        {"Sec-Fetch-Site":"cross-site"}):
            with self.subTest(headers=headers):
                for method in ("GET", "POST"):
                    response = self.client.request(method, "/api/projects", headers=headers)
                    self.assertEqual(response.status_code, 403, response.text)
                    self.assertEqual(response.headers["x-frame-options"], "DENY")
        with TestClient(create_app(self.root), base_url="http://127.0.0.1",
                        client=("192.0.2.1", 50000)) as remote:
            self.assertEqual(remote.get("/api/projects").status_code, 403)
        self.assertEqual(self.client.get("/api/session").status_code, 404)
        self.assertEqual(self.client.get("/api/projects", headers=trusted).status_code, 200)
        after = {p.relative_to(self.root): p.read_bytes() for p in self.root.rglob("*") if p.is_file()}
        self.assertEqual(before, after)

    def test_asset_agent_ui_approval_and_next_step(self):
        ids=self.fx.ids()
        hero=ids["hero"]
        candidate=self.fx.render(hero,"#446688")
        aid=candidate["attempt_id"]
        pending=self.snapshot()
        # Explicit review, then approve: neither action implicitly promotes.
        from ai_studio.core.asset_tasks.commands import candidate_action
        review=candidate_action(self.comic,hero,aid,"review")
        ap=review["approval_id"]
        approval=candidate_action(self.comic,hero,aid,"approve",ap)
        self.assertNotIn("visual_assets",self.fx.recover())
        reviewed=self.snapshot()
        self.assertNotEqual(reviewed["state_revision"],pending["state_revision"])
        wait = subprocess.run([sys.executable, "-m", "ai_studio.cli.workbench_status", str(self.comic),
                               "wait", "--since", pending["state_revision"], "--timeout", "0"],
                              capture_output=True, text=True, timeout=10, check=True)
        self.assertEqual(json.loads(wait.stdout)["status"], "changed")
        # Explicit promotion uses the original asset ledger and registry gate.
        candidate_action(self.comic,hero,aid,"promote",ap,apply=True)
        self.assertTrue(self.fx.recover()["visual_assets"]["characters"]["hero"]["references"][0]["approved"])
        from ai_studio.core.asset_tasks.render import plan_asset_render
        self.assertEqual(plan_asset_render(self.comic,ids["book"])["status"],"ready")
        latest=self.snapshot()
        self.assertNotEqual(latest["revision"],reviewed["revision"])
        next_result = subprocess.run([sys.executable, "-m", "ai_studio.cli.workbench_status", str(self.comic), "next"],
                                     capture_output=True, text=True, timeout=10, check=True)
        current = json.loads(next_result.stdout)
        self.assertEqual(current["state_revision"], latest["state_revision"])
        self.assertTrue(current.get("next_actions"), current)
        api_next=self.client.get("/api/next",params={"project":self.id}).json()
        self.assertEqual(api_next["next_actions"], current["next_actions"])
        self.assertEqual(latest["next_actions"], api_next["next_actions"])

    def test_job_and_monitor_read_only(self):
        with patch("ai_studio.web.app.monitor", return_value={"status":"unavailable","queue":{"running":None,"pending":None}}):
            self.assertEqual(self.client.get("/api/monitor").json()["status"],"unavailable")
        self.assertEqual(self.client.get("/api/jobs",params={"project":self.id}).json()["jobs"],[])
        body={"type":"arbitrary_shell","revision":self.snapshot()["revision"],"state_revision":self.snapshot()["state_revision"]}
        r=self.client.post("/api/jobs",params={"project":self.id},json=body)
        self.assertIn(r.status_code,(405,),r.text)

    def test_home_and_no_external_assets(self):
        page=self.client.get("/")
        self.assertEqual(page.status_code,200)
        self.assertIn("script-src 'self'",page.headers["content-security-policy"])
        self.assertEqual(self.client.get("/static/app.js").status_code,200)


if __name__ == "__main__":
    unittest.main()
