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

from cli import workbench_status
from core.asset_tasks.ledger import storage
from web import job_actions, job_legacy, job_monitor, job_progress, job_records, job_transport, jobs, read_model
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
                with job_transport.native_loopback_transport():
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


class _JobFixture:
    def setUp(self):
        store = tempfile.TemporaryDirectory()
        self.addCleanup(store.cleanup)
        self.root = Path(store.name)
        self.write({"kind": "comic", "shots": [{"shot_id": 1, "keyframe_t2i_prompt": "garden"}]})
        self.manager = jobs.JobManager()

    def write(self, data):
        (self.root / "project.json").write_text(json.dumps(data), encoding="utf-8")

    def request(self, kind, **fields):
        return {"type": kind, "revision": read_model.load_project(self.root)[1],
                "state_revision": read_model.state_revision(self.root), **fields}

    def wait_done(self, job_id, seconds=4):
        until = time.monotonic() + seconds
        while time.monotonic() < until:
            current = next(item for item in self.manager.status(self.root) if item["job_id"] == job_id)
            if current["state"] != "running":
                # Ensure the worker has released its project lease before reuse/cleanup.
                with storage.claim(self.root, job_records.PROJECT_CLAIM, create=False) as free:
                    if free:
                        return current
            time.sleep(0.01)
        self.fail("bounded fake workbench job did not complete")


class JobTests(_JobFixture, unittest.TestCase):
    def test_nonblocking_cross_manager_conflict_and_completed_result_redaction(self):
        action = self.request("asset_render_plan", task_id="a"*64)
        entered, finish = threading.Event(), threading.Event()
        self.addCleanup(finish.set)
        def run(root, value):
            entered.set()
            self.assertTrue(finish.wait(4))
            return {"status": "ready", "render_plan_id": "c"*64, "path": "/private/path", "prompt": "PRIVATE"}
        with patch.object(job_actions, "execute", side_effect=run):
            ack = self.manager.start(self.root, action)
            self.assertEqual(ack["state"], "running")
            self.assertTrue(entered.wait(2))
            self.assertEqual(self.manager.status(self.root)[0]["state"], "running")
            with self.assertRaises(jobs.JobConflict):
                jobs.JobManager().start(self.root, action)
            finish.set()
            result = self.wait_done(ack["job_id"])
        self.assertEqual(result["state"], "succeeded")
        self.assertEqual(result["result"], {"status": "ready", "render_plan_id": "c"*64})
        self.assertTrue(result["started_at"])
        self.assertTrue(result["finished_at"])

    def test_stale_frontend_revision_and_unsafe_action_are_rejected(self):
        action = self.request("production_render", shot_id=1, plan_id="b"*64)
        tests = [action | {"shot_id": True}, action | {"plan_id": "../cmd"},
                 action | {"command": "python -c fake"}, action | {"type": "shell"},
                 action | {"revision": "c"*64}, action | {"state_revision": "d"*64}]
        for payload in tests:
            with self.subTest(payload=payload), self.assertRaises(ValueError):
                self.manager.start(self.root, payload)
        self.assertEqual(self.manager.status(self.root), [])

    def test_lost_workbench_receipt_is_uncertain_after_restart_without_rerun(self):
        action = self.request("production_render", shot_id=1, plan_id="b"*64)
        job_records.write_start(self.root, "f"*32, action)
        with patch.object(job_actions, "execute") as render:
            result = jobs.JobManager().status(self.root)[0]
            self.assertEqual(result["state"], "uncertain")
            self.assertEqual(result["error"]["code"], "dispatch_uncertain")
            render.assert_not_called()

    def test_subprocess_claim_blocks_job_in_another_process(self):
        action = self.request("asset_render_plan", task_id="a"*64)
        code = ("from pathlib import Path; import sys; from core.asset_tasks.ledger import storage;"
                "\nwith storage.claim(Path(sys.argv[1]),'output/workbench/jobs',create=True) as lock:"
                "\n print(int(lock),flush=True); sys.stdin.readline()")
        with subprocess.Popen([sys.executable, "-c", code, str(self.root)], text=True,
                              stdin=subprocess.PIPE, stdout=subprocess.PIPE) as process:
            try:
                self.assertEqual(process.stdout.readline().strip(), "1")
                with self.assertRaises(jobs.JobConflict):
                    self.manager.start(self.root, action)
            finally:
                process.communicate("\n", timeout=5)

    def test_legacy_gate_rejects_dag_formal_and_unapproved_direct_references(self):
        base = {"kind": "comic", "quality": {"enabled": True},
                "shots": [{"shot_id": 1, "keyframe_t2i_prompt": "garden"}]}
        variants = [
            base | {"production": {"enabled": True}},
            base | {"production": {"flow": {"mode": "animation"}}},
            base | {"production": {"asset_tasks": {"enabled": True}}},
            base | {"character_ref_image": "/path/outside.png"},
            base | {"shots": [base["shots"][0] | {"visual_ref_image": "images/needs-review.png"}]},
        ]
        for project in variants:
            self.write(project)
            with self.assertRaises(ValueError):
                self.manager.start(self.root, self.request("quality_render_images", mode="comic"))
        self.assertEqual(self.manager.status(self.root), [])

    def test_legacy_launch_loss_blocks_explicit_resend_on_fresher_revision(self):
        data = {"kind": "comic", "quality": {"enabled": True},
                "shots": [{"shot_id": 1, "keyframe_t2i_prompt": "garden"}]}
        self.write(data)
        old = job_records.write_start(self.root, "f"*32,
                                     self.request("quality_render_images", mode="comic"))
        job_legacy.launch_marker(self.root, old)
        self.write(data | {"title": "new revision"})
        with self.assertRaisesRegex(ValueError, "不会重投"):
            self.manager.start(self.root, self.request("quality_render_images", mode="comic"))
        self.assertEqual(self.manager.status(self.root)[0]["state"], "uncertain")

    def test_backend_failure_is_not_success_and_exceptions_are_private(self):
        with patch.object(job_actions, "execute", return_value={"status": "failed", "error": "/private/trace"}):
            ack = self.manager.start(self.root, self.request("asset_render_plan", task_id="a"*64))
            result = self.wait_done(ack["job_id"])
        self.assertEqual(result["state"], "failed")
        self.assertEqual(result["error"]["code"], "failed")
        self.assertNotIn("/private", json.dumps(result))


class NativeJobTests(_JobFixture, unittest.TestCase):
    def setUp(self):
        super().setUp()
        self.fx = visual_fixture.ProductionIntegrationTests()
        self.fx.setUp()
        self.addCleanup(self.fx.doCleanups)
        self.root = self.fx.root

    def test_real_approval_chain_fake_gpu_success_and_explicit_new_take(self):
        from core.production import pipeline, routing
        plan = pipeline.plan_project(self.root)
        pid = plan["plan_id"]
        with patch.object(routing, "LocalVisualClient", return_value=self.fx.service):
            rejected = self.manager.start(self.root, self.request("production_render", shot_id=1, plan_id=pid))
            self.assertEqual(self.wait_done(rejected["job_id"])["state"], "blocked")
            self.assertEqual(self.fx.service.jobs, [])
            pipeline.review_project(self.root, pid)
            pipeline.review_project(self.root, pid, approve=True)
            ack = self.manager.start(self.root, self.request("production_render", shot_id=1, plan_id=pid))
            first = self.wait_done(ack["job_id"])
            self.assertEqual(first["state"], "succeeded", first)
            self.assertEqual(len(self.fx.service.jobs), 1)
            ack = self.manager.start(self.root, self.request("production_new_take", shot_id=1, plan_id=pid,
                                                           attempt_id=first["result"]["attempt_id"]))
            second = self.wait_done(ack["job_id"])
            self.assertEqual(second["state"], "succeeded", second)
            self.assertEqual(len(self.fx.service.jobs), 2)
            ack = self.manager.start(self.root, self.request("production_new_take", shot_id=1, plan_id=pid,
                                                           attempt_id=first["result"]["attempt_id"]))
            self.assertEqual(self.wait_done(ack["job_id"])["error"]["code"], "stale_revision")
            self.assertEqual(len(self.fx.service.jobs), 2)

    def test_native_submitted_recovery_gets_original_and_never_resubmits(self):
        from core.production import durable, pipeline, routing
        plan = pipeline.plan_project(self.root)
        pid = plan["plan_id"]
        pipeline.review_project(self.root, pid)
        pipeline.review_project(self.root, pid, approve=True)
        service = self.fx.service
        api = Mock(wraps=service)
        api.wait.side_effect = TimeoutError("known original ID, remote completion not yet proven")
        with patch.object(routing, "LocalVisualClient", return_value=api), patch.object(
                job_progress, "verified_queue_progress", return_value={}):
            initial = self.manager.start(self.root, self.request("production_render", shot_id=1, plan_id=pid))
            original = self.wait_done(initial["job_id"])
            self.assertEqual(original["state"], "submitted", original)
        recover = Mock()
        recover.lookup.return_value = service.wait("mock-prompt-id")
        recover.read_output.return_value = service.png
        class FakeHistory:
            def lookup(self, job):
                return recover.lookup(job)
            def read_output(self, entry):
                return recover.read_output(entry)
        with patch.object(durable, "HistoryClient", FakeHistory):
            ack = self.manager.start(self.root, self.request("production_recover", shot_id=1, plan_id=pid,
                                                           attempt_id=original["result"]["attempt_id"]))
            result = self.wait_done(ack["job_id"])
        self.assertEqual(result["state"], "succeeded", result)
        self.assertEqual(result["result"]["attempt_id"], original["result"]["attempt_id"])
        recover.lookup.assert_called_once_with("mock-prompt-id")
        recover.submit.assert_not_called()
        self.assertEqual(len(service.jobs), 1)

    def test_untrusted_media_alias_introduced_after_preflight_is_never_uploaded(self):
        from core.production import pipeline, routing
        pid = pipeline.plan_project(self.root)["plan_id"]
        pipeline.review_project(self.root,pid)
        pipeline.review_project(self.root,pid,approve=True)
        still = self.root/"frame.png"
        probe = self.root/"can-hardlink"
        try:
            os.link(still, probe)
            probe.unlink()
        except OSError as exc:
            self.skipTest(str(exc))
        fake = Mock(wraps=self.fx.service)
        def alias_then_return():
            os.link(still, probe)
            return self.fx.service.capabilities()
        fake.capabilities.side_effect = alias_then_return
        with patch.object(routing,"LocalVisualClient",return_value=fake):
            ack = self.manager.start(self.root,self.request("production_render",shot_id=1,plan_id=pid))
            result = self.wait_done(ack["job_id"])
        self.assertIn(result["state"],{"blocked","failed"},result)
        fake.upload_image.assert_not_called()
        fake.submit.assert_not_called()

    def test_real_web_entry_declines_redirected_backend_even_with_proxy_env(self):
        from core.production import pipeline
        pid = pipeline.plan_project(self.root)["plan_id"]
        pipeline.review_project(self.root, pid)
        pipeline.review_project(self.root, pid, approve=True)
        # Use the real local visual adapter, with a fake server responding
        # before upload/prompt. The alternate path must never be contacted.
        def redirect(path):
            return 302, {"Location": "/not-approved"}, {}
        with MonitorTests().fake(redirect) as (requests, _), patch.object(
                job_monitor.client, "COMFY_OUTPUT_DIR", self.root), patch.dict(
                os.environ, {"HTTP_PROXY": "http://127.0.0.1:1", "NO_PROXY": ""}):
            ack = self.manager.start(self.root, self.request("production_render", shot_id=1, plan_id=pid))
            final = self.wait_done(ack["job_id"])
        self.assertIn(final["state"], {"failed", "blocked"}, final)
        self.assertEqual(requests, [("GET", "/object_info")])

    def test_project_progress_matches_durable_binding_without_exposing_other_jobs(self):
        from core.production import pipeline, routing
        pid = pipeline.plan_project(self.root)["plan_id"]
        pipeline.review_project(self.root, pid)
        pipeline.review_project(self.root, pid, approve=True)
        service = self.fx.service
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
            ack = self.manager.start(self.root, self.request("production_render", shot_id=1, plan_id=pid))
            self.assertTrue(entered.wait(2))
            current = self.manager.status(self.root)[0]
            release.set()
            terminal = self.wait_done(ack["job_id"])
        self.assertEqual(terminal["state"], "succeeded")
        self.assertEqual(current["state"], "running")
        self.assertEqual(current["progress"]["status"], "running")
        self.assertIsNone(current["progress"]["node"])
        self.assertNotIn("other-user", json.dumps(current))


class BoundaryTests(_JobFixture, unittest.TestCase):
    def test_hard_links_in_project_inputs_and_nested_projects_block_before_render(self):
        self.write({"kind":"comic", "shots":[{"shot_id":1}], "visual_assets":{
            "scenes":{"scene":{"references":[{"approved":True,"path":"refs/place.png"}]}}}})
        action = self.request("asset_render_plan", task_id="a"*64)
        (self.root/"refs").mkdir()
        first = self.root/"place.png"
        first.write_bytes(b"fixture")
        try:
            os.link(first, self.root/"refs/place.png")
        except OSError as exc:
            self.skipTest(str(exc))
        with patch.object(job_actions, "execute") as run:
            with self.assertRaises(ValueError):
                self.manager.start(self.root, action | {"state_revision": read_model.state_revision(self.root)})
            (self.root/"refs/place.png").unlink()
            (self.root/"refs/place.png").write_bytes(b"independent fixture")
            (self.root/"refs/project.json").write_text("{}",encoding="utf-8")
            with self.assertRaises(ValueError):
                self.manager.start(self.root, action | {"state_revision": read_model.state_revision(self.root)})
            run.assert_not_called()

    def test_hard_linked_project_is_not_accepted_as_worker_input(self):
        request = self.request("asset_render_plan", task_id="a"*64)
        try:
            os.link(self.root/"project.json", self.root/"other-project.json")
        except OSError as exc:
            self.skipTest(str(exc))
        with self.assertRaises(ValueError):
            self.manager.start(self.root, request)


class LegacyRealEntryTests(_JobFixture, unittest.TestCase):
    def test_legacy_worker_fixed_command_performs_preview_only_without_free_global(self):
        from core.comfy.client import BASE_DIR
        from PIL import Image

        self.write({"kind":"comic","quality":{"enabled":True},
                    "shots":[{"shot_id":1,"keyframe_t2i_prompt":"garden"}]})
        storage_dir = tempfile.TemporaryDirectory()
        self.addCleanup(storage_dir.cleanup)
        comfy_output = Path(storage_dir.name)
        template = json.loads((BASE_DIR/"workflows/image/t2i_comic_api.json").read_text(encoding="utf-8-sig"))
        requests, history = [], {}
        class Backend(BaseHTTPRequestHandler):
            def send(self, data):
                payload=json.dumps(data).encode()
                self.send_response(200)
                self.send_header("Content-Length",str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)
            def do_GET(self):
                requests.append(("GET", self.path))
                if self.path == "/object_info":
                    self.send({node["class_type"]:{"input":{}} for node in template.values()})
                elif self.path == "/system_stats":
                    self.send({"system":{"comfyui_version":"0.50.0","argv":[]}})
                else:
                    self.send(history)
            def do_POST(self):
                requests.append(("POST",self.path))
                if self.path != "/prompt":
                    self.send_error(400)
                    return
                data=json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                prefix=next(node["inputs"]["filename_prefix"] for node in data["prompt"].values()
                            if node["class_type"] == "SaveImage")
                output=comfy_output/(prefix+"00001_.png")
                output.parent.mkdir(exist_ok=True)
                Image.new("RGB",(64,64),"green").save(output)
                history["legacy-one"]={"status":{"status_str":"success","completed":True},"outputs":{
                    "8":{"images":[{"filename":output.name,"subfolder":"quality","type":"output"}]}}}
                self.send({"prompt_id":"legacy-one"})
            def log_message(self,*_):
                pass
        server=ThreadingHTTPServer(("127.0.0.1",0),Backend)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        threading.Thread(target=server.serve_forever,daemon=True).start()
        env={"COMFY_URL":f"http://127.0.0.1:{server.server_port}","COMFY_OUTPUT":str(comfy_output)}
        with patch.dict(os.environ,env):
            ack=self.manager.start(self.root,self.request("quality_render_images",mode="comic"))
            result=self.wait_done(ack["job_id"],seconds=8)
        self.assertEqual(result["state"],"needs_review",result)
        self.assertEqual([route for method,route in requests if method=="POST"],["/prompt"])
        self.assertEqual(len(list(self.root.glob("output/review/quality/preview/*/*/candidate.json"))),1)
        self.assertFalse((self.root/"keyframes/001.png").exists(), "unreviewed still should not be promoted")


class AgentTests(unittest.TestCase):
    def run_cli(self, root, *args):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = workbench_status.main([str(root), *args])
        self.assertEqual(code, 0, out.getvalue())
        return json.loads(out.getvalue())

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
        from core.production import pipeline
        fx=visual_fixture.ProductionIntegrationTests()
        fx.setUp()
        self.addCleanup(fx.doCleanups)
        pid=pipeline.plan_project(fx.root)["plan_id"]
        unreviewed=self.run_cli(fx.root,"next")
        self.assertEqual(unreviewed["next_actions"][0]["action"],"review_plan")
        self.assertEqual(unreviewed["next_actions"][0]["plan_id"],pid)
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
