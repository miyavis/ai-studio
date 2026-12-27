"""Offline regressions for nonempty, truncated ComfyUI history."""
import unittest
from unittest.mock import patch
from urllib.parse import urlsplit

from ai_studio.core.comfy import client as cc


def _job(name, state="success"):
    return {"outputs": {"name": name}, "status": {"status_str": state, "messages": [name]}}


@patch.object(cc, "_endpoint_selected", True)
class TruncatedHistoryTests(unittest.TestCase):
    def poll(self, response, submissions, *, limit=1, timeout=21, interval=0.5):
        clock = [0.0]
        calls = []

        def get(url, timeout, operation, retries=cc.GET_RETRIES, deadline=None):
            path = urlsplit(url).path
            calls.append((path, clock[0]))
            self.assertGreater(timeout, 0)
            self.assertIsNotNone(deadline)
            self.assertLessEqual(timeout, deadline - clock[0])
            return response(path, clock[0])

        def sleep(dt):
            clock[0] += dt

        with patch.object(cc, "_get_json", side_effect=get), \
             patch.object(cc, "POLL_HISTORY_LIMIT", limit), \
             patch.object(cc.time, "monotonic", side_effect=lambda: clock[0]), \
             patch.object(cc.time, "sleep", side_effect=sleep), \
             patch.object(cc, "queue_prompt", side_effect=AssertionError("duplicate submission")):
            result = cc.wait_for_all(submissions, timeout_sec=timeout, poll_interval=interval)
        return result, calls

    def test_limited_history_contains_unrelated_job_and_target_is_complete(self):
        for limit in (None, 1):  # The server can truncate even without a requested limit.
            with self.subTest(limit=limit):
                def response(path, _):
                    if path == "/history":
                        return {"other": _job("other")}
                    self.assertEqual(path, "/history/old")
                    return {"old": _job("old")}

                result, calls = self.poll(response, {"shot": {"prompt_id": "old"}}, limit=limit)
                self.assertEqual(result["shot"]["history"]["outputs"]["name"], "old")
                self.assertEqual([path for path, _ in calls], ["/history", "/history/old"])

    def test_partial_history_and_shared_id_do_not_duplicate_probes_or_overwrite_results(self):
        def response(path, now):
            if path == "/history":
                # Later batches need not contain the original success.
                return {"a": _job("a", "error" if now else "success")}
            self.assertEqual(path, "/history/b")
            return {"b": _job("GPU error", "error")}

        jobs = {"first": {"prompt_id": "a"}, "second": {"prompt_id": "b"},
                "alias": {"prompt_id": "b"}}
        result, calls = self.poll(response, jobs, limit=None)
        self.assertEqual(result["first"]["status"], "success")
        for key in ("second", "alias"):
            self.assertEqual(result[key]["status"], "failed")
            self.assertIn("GPU error", result[key]["error"])
        self.assertEqual(sum(p == "/history/b" for p, _ in calls), 1)

    def test_missing_id_queries_throttled_transient_error_then_becomes_visible(self):
        single = []
        def response(path, now):
            if path == "/history":
                return {"other": _job("other")}
            single.append(now)
            if len(single) == 1:
                raise cc.ComfyRequestError("try later", status=503, transient=True)
            return {"mine": _job("mine")}

        result, calls = self.poll(response, {"shot": {"prompt_id": "mine"}})
        self.assertEqual(result["shot"]["status"], "success")
        self.assertEqual(len(single), 2)
        self.assertGreaterEqual(single[1] - single[0], cc.POLL_INTERVAL_MAX)
        self.assertGreater(sum(p == "/history" for p, _ in calls), len(single))

    def test_absent_id_preserves_per_key_timeout_and_finished_peer(self):
        def response(path, _):
            if path == "/history":
                return {"ready": _job("ready")}
            self.assertEqual(path, "/history/lost")
            return {}

        jobs = {"a": {"prompt_id": "ready"}, "b": {"prompt_id": "lost"}}
        result, calls = self.poll(response, jobs, timeout=3)
        self.assertEqual(result["a"]["status"], "success")
        self.assertEqual(result["b"]["status"], "failed")
        self.assertIn("lost", result["b"]["error"])
        self.assertIn("超时", result["b"]["error"])
        self.assertTrue(any(p == "/history/lost" for p, _ in calls))
        self.assertTrue(all(t < 3 for _, t in calls))

    def test_last_poll_recovers_fast_job_with_short_deadline(self):
        def response(path, now):
            if path == "/history":
                return {"other": _job("other")}
            return {"mine": _job("mine")} if now >= 1 else {}

        result, calls = self.poll(response, {"shot": {"prompt_id": "mine"}}, timeout=3)
        self.assertEqual(result["shot"]["status"], "success")
        probes = [t for p, t in calls if p == "/history/mine"]
        self.assertEqual(len(probes), 2)
        self.assertTrue(1 <= probes[1] < 3)

    def test_unavailable_single_endpoint_does_not_preempt_later_bulk_success(self):
        def response(path, now):
            if path == "/history":
                return {"mine": _job("mine")} if now else {"other": _job("other")}
            raise cc.ComfyRequestError("not found", status=404, transient=False)

        result, _ = self.poll(response, {"shot": {"prompt_id": "mine"}})
        self.assertEqual(result["shot"]["status"], "success")

if __name__ == "__main__":
    unittest.main()
