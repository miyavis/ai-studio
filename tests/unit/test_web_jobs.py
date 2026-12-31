"""Workbench tests run on temporary projects; the renderer is never a real GPU."""
from __future__ import annotations

import contextlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import urllib.request
from unittest.mock import MagicMock, Mock, patch

from ai_studio.cli import workbench_status
from ai_studio.core.asset_tasks.ledger import storage
from ai_studio.web.jobs import actions as job_actions, monitor as job_monitor, progress as job_progress, records as job_records, manager as jobs
from ai_studio.web.reads import model as read_model
from tests.integration import test_asset_commands as asset_fixture
from tests.integration import test_production_integration as visual_fixture


class MonitorTests(unittest.TestCase):
    @contextlib.contextmanager
    def fake(self, handler):
        requests = []

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                requests.append((self.command, self.path))
                code, headers, data = handler(self.path)
                self.send_response(code)
                for k, v in headers.items():
                    self.send_header(k, v)
                data = json.dumps(data).encode()
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                try:
                    self.wfile.write(data)
                except BrokenPipeError:
                    pass

            def log_message(self, *_):
                pass

        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        with server:
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            base = f"http://127.0.0.1:{server.server_port}"
            with patch.object(job_monitor.client, "COMFY_URL", base), patch.object(
                    job_monitor, "_gpu_metrics", return_value={"source": None, "devices": []}), patch.dict(
                    job_monitor._QUEUE_CACHE, {"last": -1000.0, "base": None}):
                yield requests, base
            server.shutdown()
            thread.join(timeout=2)

    def test_queue_counts_and_proofs_never_expose_graph_or_backend_argv(self):
        graph = {"8": {"class_type": "SaveImage", "inputs": {"private": "secret-prompt"}}}
        shared = {"1": {"shared": "third-party prompt"}}
        rows = [[8, "ours", graph, {"path": "/private/example"}], [2, "not-ours", shared, {}]]
        def reply(path):
            if path == "/system_stats":
                return 200, {}, {"system": {"comfyui_version": "0.50.0", "argv": ["/private/comfy.py"]},
                                 "devices": [{"type": "cuda", "name": "NVIDIA RTX 5070",
                                              "vram_total": 12 << 30, "vram_free": 8 << 30},
                                             {"type": {}, "name": "/secret"}]}
            return 200, {}, {"queue_running": [], "queue_pending": rows}
        with self.fake(reply) as (requests, _):
            m = jobs.monitor()
            receipt = {"job_id": "ours", "graph_sha256": storage.sha(storage.encoded(graph))}
            p = job_monitor.verified_queue_progress({"our-workbench-job": receipt,
                        "wrong-graph": receipt | {"graph_sha256": "0" * 64}})
            self.assertEqual(requests, [("GET", "/system_stats"), ("GET", "/queue")])
        self.assertEqual(m["status"], "online")
        self.assertEqual(m["queue"], {"scope": "comfyui_global", "running": 0, "pending": 2})
        self.assertEqual(m["system"]["devices"][0]["vram_total_bytes"], 12 << 30)
        self.assertEqual(m["progress"]["status"], "unavailable")
        self.assertEqual(p["our-workbench-job"]["queue_position"], 2)
        self.assertIsNone(p["our-workbench-job"]["step"])
        self.assertNotIn("wrong-graph", p)
        self.assertNotIn("secret", json.dumps([m, p]))
        self.assertNotIn("not-ours", json.dumps([m, p]))

    def test_redirects_and_remote_endpoints_are_never_followed(self):
        with self.fake(lambda path: (302, {"Location": "/private/redirect"}, {})) as (requests, _):
            self.assertEqual(jobs.monitor()["status"], "unavailable")
            self.assertEqual(requests, [("GET", "/system_stats")])
        with patch.object(job_monitor.client, "COMFY_URL", "http://example.invalid"), patch.object(
                job_monitor, "_gpu_metrics", return_value={"source": None, "devices": []}), patch.object(
                job_monitor.http.client, "HTTPConnection") as connection:
            self.assertEqual(jobs.monitor()["status"], "unavailable")
            connection.assert_not_called()


    def test_native_transport_ignores_environment_proxies_and_does_not_follow_redirect(self):
        with self.fake(lambda path: (302, {"Location": "/not-authorized"}, {})) as (requests, base):
            with patch.dict(os.environ, {"HTTP_PROXY": "http://127.0.0.1:1", "NO_PROXY": ""},
                            clear=False):
                from ai_studio.core.comfy.transport import scoped_loopback_transport
                with scoped_loopback_transport(base):
                    with self.assertRaises(job_monitor.client.ComfyRequestError) as error:
                        job_monitor.client._get_json(base + "/object_info", 0.5, "test", retries=0)
            self.assertEqual(error.exception.status, 302)
            self.assertEqual(requests, [("GET", "/object_info")])

    def test_native_transport_scope_resets_and_leaves_default_cli_behavior(self):
        c = job_monitor.client
        previous = c.endpoint()
        base = "http://127.0.0.1:10912"
        request = urllib.request.Request(base + "/system_stats")
        scoped, unscoped = Mock(return_value=b"scoped"), MagicMock()
        unscoped.return_value.__enter__.return_value.read.return_value = b"default"
        with patch.object(c.urllib.request, "urlopen", unscoped):
            with self.assertRaisesRegex(RuntimeError, "exit scope"):
                with c.scoped_transport(base, scoped):
                    self.assertEqual(c.endpoint(), base)
                    self.assertEqual(c._read_response(request, 1, "test"), b"scoped")
                    c.free_vram()  # a scoped task cannot touch the whole backend
                    self.assertEqual(unscoped.call_count, 0)
                    raise RuntimeError("exit scope")
            self.assertEqual(c.endpoint(), previous)
            self.assertEqual(c._read_response(request, 1, "test"), b"default")
            unscoped.assert_called_once_with(request, timeout=1)

    def test_queue_timeout_degrades_and_unknown_counts_are_null(self):
        def reply(path):
            if path == "/queue":
                time.sleep(0.18)
                return 200, {}, {"queue_running": [], "queue_pending": []}
            return 200, {}, {"system": {"comfyui_version": "0.50.0"}}
        with self.fake(reply), patch.object(job_monitor, "_READ_TIMEOUT", 0.1):
            m = jobs.monitor()
        self.assertEqual(m["status"], "degraded")
        self.assertIsNone(m["queue"]["running"])

    def test_gpu_command_uses_only_fixed_query_and_leaves_invalid_metrics_unknown(self):
        with tempfile.TemporaryDirectory() as tmp:
            exe = Path(tmp) / job_monitor._GPU_TOOL
            exe.write_bytes(b"fake")
            exe.chmod(0o755)
            with patch("os.get_exec_path", return_value=[".", tmp]), patch.object(
                    job_monitor.subprocess,"run", return_value=Mock(stdout="0, 32, 350, 12500\n1, N/A, 9, 10\n2, 300, 30, 20")) as run:
                data = job_monitor._gpu_metrics()
            self.assertEqual(run.call_args.args[0], [str(exe),
                "--query-gpu=index,utilization.gpu,memory.used,memory.total", "--format=csv,noheader,nounits"])
            self.assertEqual(data["devices"][0]["utilization_percent"], 32)
            self.assertIsNone(data["devices"][1]["utilization_percent"])
            self.assertIsNone(data["devices"][2]["memory_used_mib"])


class HistoricalReceiptTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name).resolve()
        (self.root / "project.json").write_text('{"kind":"comic","shots":[]}', encoding="utf-8")

    def receipt(self, *, action=None, state=None, result=None, error=None):
        action = action or {"type":"quality_render_images","mode":"comic",
                            "revision":"a"*64,"state_revision":"b"*64}
        row = {"job_id":"f"*32,"type":action["type"],"action":action,
               "started_at":"2026-01-01T00:00:00+00:00"}
        directory = self.root / job_records.job_prefix(row["job_id"])
        directory.mkdir(parents=True, exist_ok=True)
        (directory/"started.json").write_bytes(storage.encoded(row))
        if state is not None:
            (directory/"result.json").write_bytes(storage.encoded({
                "start_sha256":storage.sha(storage.encoded(row)), "state":state,
                "finished_at":"2026-01-01T00:01:00+00:00","result":result,"error":error}))
        return directory

    def test_old_running_receipt_without_lock_is_uncertain_and_never_written(self):
        directory = self.receipt()
        before = (directory/"started.json").read_bytes()
        row, = jobs.status(self.root)
        self.assertEqual(row["state"], "uncertain")
        self.assertEqual(row["error"]["code"], "dispatch_uncertain")
        self.assertEqual(before, (directory/"started.json").read_bytes())
        self.assertFalse((directory/"result.json").exists())

    def test_old_terminal_receipt_scrubs_private_payload(self):
        self.receipt(state="failed",result={"status":"failed","path":"/private/path","prompt":"PRIVATE"},
                     error={"code":"failed","message":"sensitive stack trace"})
        row, = jobs.status(self.root)
        self.assertEqual(row["state"],"failed")
        self.assertEqual(row["result"],{"status":"failed"})
        text = json.dumps(row)
        for secret in ("/private/path","PRIVATE","sensitive stack trace"):
            self.assertNotIn(secret,text)

    def test_old_receipt_invalid_schema_and_tamper_are_rejected(self):
        directory = self.receipt(action={"type":"shell","revision":"a"*64,"state_revision":"b"*64})
        with self.assertRaises(ValueError):
            jobs.status(self.root)
        directory = self.receipt(state="succeeded",result={"status":"ready"})
        path = directory/"result.json"
        data = json.loads(path.read_bytes())
        data["start_sha256"] = "0"*64
        path.write_bytes(storage.encoded(data))
        with self.assertRaises(ValueError):
            jobs.status(self.root)


    def test_project_progress_matches_durable_binding_without_exposing_other_jobs(self):
        from ai_studio.core.production import pipeline, routing
        from datetime import datetime, timezone
        from concurrent.futures import ThreadPoolExecutor
        fx = visual_fixture.ProductionIntegrationTests()
        fx.setUp()
        self.addCleanup(fx.doCleanups)
        self.root = fx.root
        pid = pipeline.plan_project(self.root)["plan_id"]
        pipeline.review_project(self.root, pid)
        pipeline.review_project(self.root, pid, approve=True)
        service = fx.service
        entered, release = threading.Event(), threading.Event()
        self.addCleanup(release.set)
        fake = Mock(wraps=service)
        def waiting(prompt_id):
            entered.set()
            if not release.wait(4):
                raise TimeoutError("test did not release fake ComfyUI")
            return service.wait(prompt_id)
        fake.wait.side_effect = waiting
        def read_queue(_base, route):
            self.assertEqual(route, "/queue")
            return {"queue_running": [[1, "mock-prompt-id", service.jobs[0], {"secret":"never return"}]],
                    "queue_pending": [[2, "other-user", {"1":{"secret":"never return"}}]]}
        with patch.object(routing, "LocalVisualClient", return_value=fake), patch.object(
                job_monitor, "_selected_endpoint", return_value="http://127.0.0.1:9988"), patch.object(
                job_monitor, "_local_get", side_effect=read_queue), patch.dict(
                job_monitor._QUEUE_CACHE, {"last": -1000.0, "base": None}):
            directory = self.receipt(action={"type":"production_render","shot_id":1,"plan_id":pid,
                                            "revision":"a"*64,"state_revision":"b"*64})
            row = json.loads((directory/"started.json").read_bytes())
            row["started_at"] = datetime.now(timezone.utc).isoformat()
            (directory/"started.json").write_bytes(storage.encoded(row))
            with ThreadPoolExecutor(1) as pool:
                future = pool.submit(pipeline.render_shot,self.root,1,pid,client=fake)
                try:
                    self.assertTrue(entered.wait(2))
                    current = jobs.status(self.root)[0]
                finally:
                    release.set()
                terminal = future.result(timeout=10)
        self.assertEqual(terminal["status"], "rendered")
        self.assertEqual(current["state"], "uncertain")
        self.assertEqual(current["progress"]["status"], "running")
        self.assertIsNone(current["progress"]["node"])
        self.assertNotIn("other-user", json.dumps(current))


class AgentTests(unittest.TestCase):
    def run_cli(self, root, *args):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = workbench_status.main([str(root), *args])
        self.assertEqual(code, 0, out.getvalue())
        return json.loads(out.getvalue())

    def test_summary_reuses_snapshot_and_preserves_unknown_progress(self):
        for kind in ("mv", "comic"):
            with self.subTest(kind=kind), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                (root/"project.json").write_text(json.dumps({"kind":kind, "shots":[
                    {"shot_id":1,"keyframe_t2i_prompt":"unneeded full prompt"}]}), encoding="utf-8")
                with patch("subprocess.Popen", side_effect=AssertionError("external call")), \
                     patch("ai_studio.core.production.pipeline.plan_project", side_effect=AssertionError("replan")), \
                     patch.object(workbench_status, "project_snapshot", wraps=read_model.project_snapshot) as read:
                    short = self.run_cli(root, "status", "--summary")
                    read.assert_called_once_with(root)
                full = self.run_cli(root, "status")
                self.assertEqual(short["state_revision"], full["state_revision"])
                self.assertIsNone(short["shot_progress"]["go_shots"])
                self.assertNotIn("shots", short["shot_progress"])
                self.assertNotIn("unneeded full prompt", json.dumps(short))
                self.assertIn("music_timeline" if kind == "mv" else "dialogue", short)
                self.assertNotIn("dialogue" if kind == "mv" else "music_timeline", short)
                self.assertEqual(short["role_briefs"], {"art":{"task":"visual_concept"},
                                 "sound":{"task":"song_brief"}} if kind == "mv" else {})
                self.assertEqual([x["action"] for x in short["next_actions"]],
                                 [x["action"] for x in full["next_actions"]])

    def test_summary_reports_verified_short_preview_separately_from_formal_delivery(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root/"project.json").write_text('{"kind":"mv","shots":[{"shot_id":1}]}', encoding="utf-8")
            snapshot = read_model.project_snapshot(root)
            snapshot["delivery"].update(preview_status="verified", preview={
                "verified": True, "frames": 648, "fps": 24, "size": [1080,1920],
                "shots": [{"shot_id":1}], "covers": [{},{}],
                "video": {"path":"output/delivery/preview-film.mp4", "sha256":"a"*64}})
            short = workbench_status._summary(snapshot)
            self.assertEqual(short["delivery"]["preview_status"], "verified")
            self.assertEqual(short["delivery"]["preview"], {
                "verified":True, "frames":648, "fps":24, "size":[1080,1920],
                "shot_count":1, "cover_count":2})
            self.assertEqual(short["delivery"]["formal_exports"], [])
            self.assertEqual(short["delivery"]["independent"], [])
            self.assertEqual(short["delivery"]["status"], "none")
            self.assertNotIn("preview-film.mp4", json.dumps(short))

    def test_creative_roles_wait_for_music_or_measured_dialogue(self):
        for kind in ("mv", "comic"):
            with self.subTest(kind=kind), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                (root/"project.json").write_text(json.dumps({"kind":kind, "shots":[{"shot_id":1}],
                    "screenplay":{"status":"confirmed","shots":[{"number":1}]}}), encoding="utf-8")
                snapshot = read_model.project_snapshot(root)
                line = {"mode":"dialogue","audio":{"approved":True}, "windows":[]}
                intent = {"formal_ready":False,"timeline":{"shots":[{"shot_id":1,"dialogue":line}]}}
                snapshot["flow"]["intent"] = intent
                snapshot["shot_progress"]["proof_status"] = "blocked"
                def tasks():
                    return {key: row["task"] for key, row in workbench_status._summary(snapshot)["role_briefs"].items()}

                if kind == "mv":
                    self.assertEqual(tasks(), {"art":"visual_concept","sound":"song_brief"})
                    snapshot["project"]["production"] = {"enabled":True, "asset_tasks":{"enabled":True}}
                    snapshot["asset_tasks"].update(enabled=True, status="ready", tasks=[], all_approved=True)
                    self.assertTrue(workbench_status._summary(snapshot)["asset_tasks"]["not_required"])
                    self.assertNotIn("art", tasks())
                    snapshot["asset_tasks"]["status"] = "blocked"
                    self.assertIn("art", tasks())
                    snapshot["asset_tasks"]["status"] = "ready"
                    snapshot["music"].update(status="approved", selected={"sha256":"a"*64})
                    self.assertEqual(tasks()["sound"], "music_timing")
                    snapshot["music_timeline"]["status"] = "approved"
                else:
                    self.assertEqual(tasks(), {"art":"cast_and_sets","sound":"voice_design"})
                    intent["formal_ready"] = True
                    self.assertNotIn("camera", tasks())
                    line["windows"] = [{"start":0.4,"end":1.3}]
                snapshot["shot_progress"]["proof_status"] = "unknown"
                intent["formal_ready"] = True
                snapshot["asset_tasks"].update(all_approved=True, tasks=[{"status":"approved"}])
                self.assertEqual(tasks(), {"camera":"phrase_shots" if kind == "mv" else "dialogue_shots"})

    def test_role_briefs_split_current_reviews_from_repairs_and_skip_inflight(self):
        progress = {"stage":"video","proof_status":"verified","plan_id":"p","total":5,"go_shots":1,
                    "shots":[{"shot_id":1,"current":False,"qc_status":"fail"},
                             {"shot_id":1,"current":True,"qc_status":"missing"},
                             {"shot_id":2,"current":True,"qc_status":"fail"},
                             {"shot_id":3,"current":True,"qc_status":"pass"},
                             {"shot_id":4,"current":True,"qc_status":"missing"},
                             {"shot_id":5,"current":True,"qc_status":"mismatch"}]}
        snapshot = {"kind":"comic","shot_progress":progress,"native_jobs":[{"shot_id":4}],
                    "production":{"plan_id":"p","approval_status":"approved"}}
        self.assertEqual(workbench_status._role_briefs(snapshot, None), {
            "qa":{"task":"review_video","shot_ids":[1]}, "art":{"task":"identity_notes","shot_ids":[2]},
            "camera":{"task":"continuity_notes","shot_ids":[2]}})
        progress["selection_status"] = "multiple_exports"
        self.assertEqual(workbench_status._role_briefs(snapshot, None), {})
        progress["selection_status"] = "not_recorded"
        progress["shots"][0]["current"] = True
        self.assertEqual(workbench_status._role_briefs(snapshot, None), {})

    def test_postproduction_waits_for_all_current_shots_and_matching_export(self):
        for kind in ("mv", "comic"):
            with self.subTest(kind=kind):
                progress = {"stage":"video","proof_status":"verified","plan_id":"p","total":1,"go_shots":1,
                            "failed_shots":1,"shots":[{"shot_id":1,"current":True,"qc_status":"pass"}]}
                delivery = {"formal_exports":[],"independent":[]}
                snapshot = {"kind":kind,"shot_progress":progress,"native_jobs":[],"delivery":delivery,
                            "production":{"plan_id":"p","approval_status":"approved"}}
                self.assertEqual(workbench_status._role_briefs(snapshot, None), {})
                progress["failed_shots"] = 0
                export = {"plan_id":"p","export_id":"e","verified":True,"current_plan":True}
                delivery["formal_exports"] = [dict(export, current_soundtrack=False)]
                export["current_soundtrack"] = True
                self.assertEqual(workbench_status._role_briefs(snapshot, None), {
                    "sound":{"task":"lyrics_and_sync" if kind == "mv" else "score_and_mix"},
                    "camera":{"task":"cut_notes"}})
                delivery["formal_exports"] = [export]
                self.assertEqual(workbench_status._role_briefs(snapshot, None),
                                 {"qa":{"task":"review_delivery","export_id":"e"}})
                delivery["independent"] = [dict(export, visual_qc_go=True)]
                self.assertEqual(workbench_status._role_briefs(snapshot, None), {})

    def test_summary_keeps_active_jobs_and_current_qc_without_counting_old_takes(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root/"project.json").write_text('{"kind":"comic","shots":[]}', encoding="utf-8")
            snapshot = read_model.project_snapshot(root)
            snapshot["native_jobs"] = [{"shot_id":2,"job_id":"pending","current_plan":True}]
            snapshot["shot_progress"].update(stage="video", proof_status="verified", go_shots=1,
                needs_repair_shots=0, shots=[{"shot_id":1,"qc_status":"fail"},{"shot_id":1,"qc_status":"pass"}])
            snapshot["flow"]["intent"] = {"timeline":{"shots":[
                {"dialogue":{"mode":"voiceover","audio":{"approved":True},"windows":[{}]}},
                {"dialogue":{"mode":"dialogue","windows":[]}}, {"dialogue":{"mode":"silent"}}]}}
            short = workbench_status._summary(snapshot)
            self.assertEqual(short["native_jobs"], snapshot["native_jobs"])
            self.assertEqual(short["shot_progress"]["needs_repair_shots"], 0)
            self.assertEqual(short["dialogue"], {"recorded_voice_shots":2,"approved_with_windows":1})

    def test_quality_without_flow_reports_advice_and_wait_is_bounded(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root/"project.json").write_text(json.dumps({"kind":"comic","quality":{"enabled":True},
                 "shots":[{"shot_id":1,"keyframe_t2i_prompt":"garden"}]}), encoding="utf-8")
            latest = self.run_cli(root, "next")
            self.assertEqual(latest["next_status"], "needs_action")
            self.assertEqual(latest["next_actions"][0]["action"], "inspect_missing_images")
            self.assertEqual(self.run_cli(root, "wait","--timeout","0","--since",latest["state_revision"])["status"],"timeout")
            self.assertEqual(self.run_cli(root, "wait","--timeout","0","--since","0"*64)["status"],"changed")
            with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
                workbench_status.main([str(root), "wait", "--timeout", "61"])

    def test_formal_without_flow_suggests_render_then_qc_and_does_not_run_either(self):
        from ai_studio.core.production import pipeline
        fx=visual_fixture.ProductionIntegrationTests()
        fx.setUp()
        self.addCleanup(fx.doCleanups)
        pid=pipeline.plan_project(fx.root)["plan_id"]
        unreviewed=self.run_cli(fx.root,"next")
        self.assertEqual(unreviewed["next_actions"][0]["action"],"inspect_plan")
        self.assertNotIn("plan_id",unreviewed["next_actions"][0])
        pipeline.review_project(fx.root,pid)
        frozen=self.run_cli(fx.root,"next")
        self.assertEqual(frozen["next_actions"][0]["action"],"explicit_approve")
        self.assertEqual(frozen["next_actions"][0]["argv"][-1],pid)
        pipeline.review_project(fx.root,pid,approve=True)
        before=self.run_cli(fx.root,"next")
        self.assertEqual(before["next_actions"][0]["action"],"render_approved_shot",before)
        self.assertEqual(before["next_actions"][0]["plan_id"],pid)
        self.assertEqual(fx.service.jobs,[])
        candidate=pipeline.render_shot(fx.root,1,pid,client=fx.service)
        after=self.run_cli(fx.root,"next")
        self.assertEqual(after["next_actions"][0]["action"],"qc_candidate",after)
        self.assertEqual(after["next_actions"][0]["attempt_id"],candidate["attempt_id"])
        self.assertEqual(len(fx.service.jobs),1)

    def test_real_asset_candidate_approval_updates_next_without_new_ledger(self):
        fx = asset_fixture.AssetWorkflowTest()
        fx.setUp()
        self.addCleanup(fx.doCleanups)
        task_id = fx.ids()["hero"]
        rec = fx.render(task_id,"#485d36")
        original = self.run_cli(fx.root,"next")
        actions = [row["action"] for row in original["next_actions"] if row.get("task_id") == task_id]
        self.assertIn("review_candidate", actions, original)
        fx.approval(task_id, rec)
        after = self.run_cli(fx.root,"wait","--timeout","1","--since",original["state_revision"])
        self.assertEqual(after["status"],"changed", after)
        self.assertEqual(after["revision"], original["revision"])
        self.assertIn("promote", [row["action"] for row in after["next_actions"] if row.get("task_id") == task_id],
                      after)
        self.assertFalse((fx.root/"output/workbench").exists())
