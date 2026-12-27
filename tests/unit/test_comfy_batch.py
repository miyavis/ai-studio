"""Offline tests for ComfyUI batch submission and combined polling."""
import unittest
from unittest.mock import patch

from ai_studio.core.comfy import client as cc


def _item(prompt_id, status="success"):
    return {"status": {"status_str": status, "messages": []}, "outputs": {"id": prompt_id}}


class QueuePromptsTests(unittest.TestCase):
    def test_results_keyed_by_caller_not_submission_order(self):
        with patch.object(cc, "queue_prompt", side_effect=["p2", RuntimeError("boom"), "p1"]) as submit:
            result = cc.queue_prompts([("shot2", {}), ("shot3", {}), ("shot1", {})])
        self.assertEqual(result["shot2"]["prompt_id"], "p2")
        self.assertEqual(result["shot1"]["prompt_id"], "p1")
        self.assertIn("boom", result["shot3"]["error"])
        self.assertIsNone(result["shot3"]["prompt_id"])
        self.assertEqual(submit.call_count, 3)

    def test_post_is_never_retried(self):
        with patch.object(cc, "queue_prompt", side_effect=RuntimeError("boom")) as submit:
            result = cc.queue_prompts([("shot1", {})])
        self.assertEqual(submit.call_count, 1)
        self.assertIsNone(result["shot1"]["prompt_id"])
        self.assertIn("boom", result["shot1"]["error"])


@patch.object(cc, "_endpoint_selected", True)
class WaitForAllTests(unittest.TestCase):
    def _fake_get_json(self, seq, urls):
        items = iter(seq)

        def fake(url, timeout, operation, retries=cc.GET_RETRIES, deadline=None):
            urls.append(url)
            item = next(items)
            if isinstance(item, Exception):
                raise item
            return item

        return fake

    def test_maps_results_by_prompt_id_not_submission_order(self):
        submissions = {"shot2": {"prompt_id": "p2"}, "shot1": {"prompt_id": "p1"}}
        urls = []
        fake = self._fake_get_json([{"p1": _item("p1"), "p2": _item("p2")}], urls)
        with patch.object(cc.time, "monotonic", return_value=0.0), \
             patch.object(cc.time, "sleep"), \
             patch.object(cc, "_get_json", side_effect=fake):
            result = cc.wait_for_all(submissions)
        self.assertEqual(result["shot1"]["history"]["outputs"]["id"], "p1")
        self.assertEqual(result["shot2"]["history"]["outputs"]["id"], "p2")
        self.assertEqual(result["shot1"]["status"], "success")

    def test_one_history_request_per_round(self):
        submissions = {"a": {"prompt_id": "pa"}, "b": {"prompt_id": "pb"}}
        urls = []
        fake = self._fake_get_json([{"pa": _item("pa")}, {"pa": _item("pa"), "pb": _item("pb")}], urls)
        with patch.object(cc.time, "monotonic", return_value=0.0), \
             patch.object(cc.time, "sleep"), \
             patch.object(cc, "_get_json", side_effect=fake):
            result = cc.wait_for_all(submissions)
        self.assertEqual([u for u in urls if u.endswith("/history")], [cc.COMFY_URL + "/history"] * 2)
        self.assertFalse(any("/history/p" in u for u in urls))
        self.assertEqual(result["a"]["status"], "success")
        self.assertEqual(result["b"]["status"], "success")

    def test_submission_failure_is_recorded_per_key(self):
        submissions = {
            "bad": {"prompt_id": None, "error": "HTTP 400"},
            "good": {"prompt_id": "pg"},
        }
        urls = []
        fake = self._fake_get_json([{"pg": _item("pg")}], urls)
        with patch.object(cc.time, "monotonic", return_value=0.0), \
             patch.object(cc.time, "sleep"), \
             patch.object(cc, "_get_json", side_effect=fake):
            result = cc.wait_for_all(submissions)
        self.assertEqual(result["bad"]["status"], "failed")
        self.assertIn("HTTP 400", result["bad"]["error"])
        self.assertEqual(result["good"]["status"], "success")

    def test_node_error_is_recorded(self):
        submissions = {"a": {"prompt_id": "pa"}}
        urls = []
        fake = self._fake_get_json([{"pa": _item("pa", status="error")}], urls)
        with patch.object(cc.time, "monotonic", return_value=0.0), \
             patch.object(cc.time, "sleep"), \
             patch.object(cc, "_get_json", side_effect=fake):
            result = cc.wait_for_all(submissions)
        self.assertEqual(result["a"]["status"], "failed")
        self.assertIn("节点执行报错", result["a"]["error"])

    def test_timeout_recorded_for_each_pending_key(self):
        submissions = {"a": {"prompt_id": "pa"}, "b": {"prompt_id": "pb"}}
        with patch.object(cc.time, "monotonic", return_value=0.0):
            result = cc.wait_for_all(submissions, timeout_sec=0)
        self.assertEqual(result["a"]["status"], "failed")
        self.assertEqual(result["b"]["status"], "failed")
        self.assertIn("超时", result["a"]["error"])

    def test_empty_history_falls_back_to_single_query(self):
        submissions = {"a": {"prompt_id": "pa"}}
        urls = []

        def fake(url, timeout, operation, retries=cc.GET_RETRIES, deadline=None):
            urls.append(url)
            return {} if url.endswith("/history") else {"pa": _item("pa")}

        with patch.object(cc.time, "monotonic", return_value=0.0), \
             patch.object(cc.time, "sleep"), \
             patch.object(cc, "_get_json", side_effect=fake):
            result = cc.wait_for_all(submissions)
        self.assertEqual(result["a"]["status"], "success")
        self.assertTrue(any(u.endswith("/history/pa") for u in urls))

    def test_deadline_exceeded_mid_retry_marks_keys_failed(self):
        submissions = {"a": {"prompt_id": "pa"}}
        clock = {"t": 0.0}

        def fake_monotonic():
            clock["t"] += 1.0
            return clock["t"]

        with patch.object(cc.urllib.request, "urlopen", side_effect=TimeoutError("read timed out")), \
             patch.object(cc.time, "monotonic", side_effect=fake_monotonic), \
             patch.object(cc.time, "sleep"):
            result = cc.wait_for_all(submissions, timeout_sec=2)
        self.assertEqual(result["a"]["status"], "failed")
        self.assertIn("超时", result["a"]["error"])


class BatchSizeTests(unittest.TestCase):
    def test_batched_uses_configured_size(self):
        with patch.object(cc, "BATCH_SIZE", 3):
            self.assertEqual(list(cc.batched(range(7))), [[0, 1, 2], [3, 4, 5], [6]])

    def test_batched_caps_at_max(self):
        self.assertEqual(len(list(cc.batched(range(20), size=100))[0]), cc.MAX_BATCH_SIZE)


if __name__ == "__main__":
    unittest.main()
