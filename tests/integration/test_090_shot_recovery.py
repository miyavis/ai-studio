"""Crash and retry behavior through the actual production CLI, using only mock I/O."""
from unittest.mock import patch
from tests.integration import test_production_integration as fixture
import unittest


class RecoveryTests(unittest.TestCase):
    def setUp(self):
        self.c = fixture.ProductionIntegrationTests()
        self.c.setUp()
        self.addCleanup(self.c.doCleanups)
        self.pid = self.c.approve()
        self.api = self.c.service

    def test_crash_after_post_recovers_original_without_second_post(self):
        with patch("ai_studio.core.production.routing.LocalVisualClient", return_value=self.api):
            with patch.object(self.api, "wait", side_effect=KeyboardInterrupt):
                with self.assertRaises(KeyboardInterrupt):
                    self.c.cli("render", 1, self.pid)
            self.assertEqual(len(self.api.jobs), 1)
            pending = self.c.cli("report")
            self.assertEqual(pending["attempt_counts"], {"submitted": 1})
            repeat = self.c.cli("render", 1, self.pid, ok=False)
            self.assertEqual(repeat["status"], "submitted")
            self.assertEqual(len(self.api.jobs), 1)
            self.assertEqual(repeat["job_id"], "mock-prompt-id")

    def _history(self):
        graph=self.api.jobs[-1]
        return {"prompt":[0,"mock-prompt-id",graph,{}],
                "status":{"status_str":"success","completed":True},
                "outputs":{"2":{"images":[{"type":"output","subfolder":"",
                    "filename":graph["2"]["inputs"]["filename_prefix"]+"_00001_.png"}]}}}

    def test_get_only_recovery_and_reuse(self):
        with patch("ai_studio.core.production.routing.LocalVisualClient", return_value=self.api):
            with patch.object(self.api,"wait",side_effect=RuntimeError("timeout")):
                attempt=self.c.cli("render",1,self.pid,ok=False)
            self.assertEqual(attempt["status"],"submitted")
            with patch("ai_studio.core.production.durable.HistoryClient",return_value=self.api), patch.object(
                    self.api,"lookup",create=True,return_value=self._history()) as get:
                done=self.c.cli("recover",1,attempt["attempt_id"],self.pid)
                self.assertEqual(done["status"],"rendered")
                self.assertEqual(self.c.cli("recover",1,attempt["attempt_id"],self.pid),done)
                get.assert_called_once_with("mock-prompt-id")
            self.assertEqual(self.c.cli("render",1,self.pid),done)
            self.assertEqual(len(self.api.jobs),1)
            self.c.cli("new-take",1,self.pid)
            self.assertEqual(len(self.api.jobs),2)

    def test_unknown_response_needs_explicit_manual_check(self):
        with patch("ai_studio.core.production.routing.LocalVisualClient",return_value=self.api):
            with patch.object(self.api,"submit",side_effect=RuntimeError("lost response")):
                attempt=self.c.cli("render",1,self.pid,ok=False)
            self.assertEqual(attempt["status"],"unconfirmed")
            self.c.cli("recover",1,attempt["attempt_id"],self.pid,ok=False)
            self.assertEqual(self.c.cli("new-take",1,self.pid,ok=False)["status"],"unconfirmed")
            self.c.cli("new-take",1,self.pid,"--acknowledge-unconfirmed",attempt["attempt_id"])
            self.assertEqual(len(self.api.jobs),1)

    def test_history_mismatch_and_revoked_approval_block(self):
        with patch("ai_studio.core.production.routing.LocalVisualClient",return_value=self.api):
            with patch.object(self.api,"wait",side_effect=RuntimeError("timeout")):
                attempt=self.c.cli("render",1,self.pid,ok=False)
            hist=self._history();hist["prompt"][1]="other"
            with patch("ai_studio.core.production.durable.HistoryClient",return_value=self.api), patch.object(
                     self.api,"lookup",create=True,return_value=hist):
                self.c.cli("recover",1,attempt["attempt_id"],self.pid,ok=False)
            self.assertEqual(self.c.cli("report")["attempt_counts"],{"submitted":1})
            next(self.c.root.rglob("approval.json")).unlink()
            with patch("ai_studio.core.production.durable.HistoryClient") as history:
                self.c.cli("recover",1,attempt["attempt_id"],self.pid,ok=False)
                history.assert_not_called()
            self.assertEqual(len(self.api.jobs),1)

    def test_concurrent_new_take_cannot_race_active_render(self):
        original_wait=self.api.wait
        def wait(job):
            blocked=self.c.cli("new-take",1,self.pid,ok=False)
            self.assertEqual(blocked["status"],"blocked")
            return original_wait(job)
        with patch("ai_studio.core.production.routing.LocalVisualClient",return_value=self.api), patch.object(
                self.api,"wait",side_effect=wait):
            self.c.cli("render",1,self.pid)
        self.assertEqual(len(self.api.jobs),1)

    def test_original_history_wrong_prefix_and_wrong_canvas_stay_submitted(self):
        import io
        from PIL import Image
        with patch("ai_studio.core.production.routing.LocalVisualClient",return_value=self.api):
            with patch.object(self.api,"wait",side_effect=RuntimeError("timeout")):
                attempt=self.c.cli("render",1,self.pid,ok=False)
            hist=self._history()
            hist["outputs"]["2"]["images"][0]["filename"]="another_job_00001_.png"
            with patch("ai_studio.core.production.durable.HistoryClient",return_value=self.api), patch.object(
                    self.api,"lookup",create=True,return_value=hist):
                self.c.cli("recover",1,attempt["attempt_id"],self.pid,ok=False)
            small=io.BytesIO();Image.new("RGB",(16,16),"orange").save(small,"PNG")
            with patch("ai_studio.core.production.durable.HistoryClient",return_value=self.api), patch.object(
                    self.api,"lookup",create=True,return_value=self._history()), patch.object(
                    self.api,"read_output",return_value=small.getvalue()):
                self.c.cli("recover",1,attempt["attempt_id"],self.pid,ok=False)
            self.assertEqual(self.c.cli("report")["attempt_counts"],{"submitted":1})
            self.assertFalse(any(self.c.root.rglob("candidate.png")))
            self.assertEqual(len(self.api.jobs),1)

    def test_backend_confirmed_failure_allows_only_explicit_new_take(self):
        with patch("ai_studio.core.production.routing.LocalVisualClient",return_value=self.api):
            with patch.object(self.api,"wait",side_effect=RuntimeError("timeout")):
                attempt=self.c.cli("render",1,self.pid,ok=False)
            hist=self._history();hist["status"]={"status_str":"error","completed":False}
            with patch("ai_studio.core.production.durable.HistoryClient",return_value=self.api), patch.object(
                 self.api,"lookup",create=True,return_value=hist):
                done=self.c.cli("recover",1,attempt["attempt_id"],self.pid,ok=False)
            self.assertEqual(done["status"],"failed")
            self.assertEqual(self.c.cli("render",1,self.pid,ok=False)["status"],"failed")
            self.assertEqual(len(self.api.jobs),1)
            self.c.cli("new-take",1,self.pid)
            self.assertEqual(len(self.api.jobs),2)

    def test_new_approval_same_effect_never_duplicates_unresolved_old_job(self):
        with patch("ai_studio.core.production.routing.LocalVisualClient",return_value=self.api):
            with patch.object(self.api,"wait",side_effect=RuntimeError("timeout")):
                original=self.c.cli("render",1,self.pid,ok=False)
            self.c.project["title"]="renamed";self.c.save();new_pid=self.c.approve()
            self.assertNotEqual(new_pid,self.pid)
            repeat=self.c.cli("render",1,new_pid,ok=False)
            self.assertEqual(repeat["attempt_id"],original["attempt_id"])
            self.assertEqual(repeat["plan_id"],self.pid)
            self.assertEqual(len(self.api.jobs),1)

    def test_initial_wait_must_prove_original_graph_job_and_output(self):
        def wrong_job(job):
            hist=self._history();hist["prompt"][1]="other-job";return hist
        with patch("ai_studio.core.production.routing.LocalVisualClient",return_value=self.api), patch.object(
                self.api,"wait",side_effect=wrong_job):
            result=self.c.cli("render",1,self.pid,ok=False)
        self.assertEqual(result["status"],"submitted")
        self.assertFalse(any(self.c.root.rglob("candidate.png")))

    def test_stale_same_effect_inspect_is_get_only_new_take_requires_verified_terminal(self):
        with patch("ai_studio.core.production.routing.LocalVisualClient",return_value=self.api):
            with patch.object(self.api,"wait",side_effect=RuntimeError("timeout")):
                original=self.c.cli("render",1,self.pid,ok=False)
            self.c.project["title"]="renamed";self.c.save();new_pid=self.c.approve()
            report=self.c.cli("report")
            self.assertEqual(report["unresolved_attempts"][0]["plan_id"],self.pid)
            with patch("ai_studio.core.production.durable.HistoryClient",return_value=self.api), patch.object(
                    self.api,"lookup",create=True,return_value=None),patch.object(self.api,"read_output") as fetch:
                self.assertEqual(self.c.cli("inspect-job",1,original["attempt_id"],self.pid)["remote_state"],"not_found")
                self.c.cli("new-take",1,new_pid,"--acknowledge-prior-job",original["attempt_id"],ok=False)
                fetch.assert_not_called()
            self.assertEqual(len(self.api.jobs),1)
            with patch("ai_studio.core.production.durable.HistoryClient",return_value=self.api),patch.object(
                    self.api,"lookup",create=True,return_value=self._history()),patch.object(self.api,"read_output") as fetch:
                observed=self.c.cli("inspect-job",1,original["attempt_id"],self.pid)
                self.assertEqual(observed["remote_state"],"success")
                self.assertFalse(observed["publication"])
                self.c.cli("recover",1,original["attempt_id"],self.pid,ok=False)
                fetch.assert_not_called()
            with patch("ai_studio.core.production.durable.HistoryClient",return_value=self.api),patch.object(
                    self.api,"lookup",create=True,return_value=self._history()):
                self.c.cli("new-take",1,new_pid,"--acknowledge-prior-job",original["attempt_id"])
            self.assertEqual(len(self.api.jobs),2)

    def test_terminal_corrupted_accepted_receipt_blocks_reuse_and_delivery(self):
        with patch("ai_studio.core.production.routing.LocalVisualClient",return_value=self.api):
            done=self.c.cli("render",1,self.pid)
            next(self.c.root.rglob("submitted.json")).write_bytes(b"{}")
            self.c.cli("render",1,self.pid,ok=False)
            self.c.cli("finish",1,done["attempt_id"],"delivery/unsafe.png","--accept-review",ok=False)
        self.assertEqual(len(self.api.jobs),1)
        self.assertFalse((self.c.root/"delivery/unsafe.png").exists())
