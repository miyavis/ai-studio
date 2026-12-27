"""Offline tests for ComfyUI request classification and retry semantics."""
import http.client
import io
import json
import unittest
import urllib.error
import urllib.request
from unittest.mock import MagicMock, patch

from ai_studio.core.comfy import client as cc


def _response(payload: bytes):
    cm = MagicMock()
    cm.__enter__.return_value.read.return_value = payload
    cm.__exit__.return_value = False
    return cm


def _urlopen_sequence(items):
    """Finite sequence: an unexpected extra call fails the test via StopIteration."""
    seq = iter(items)

    def fake(req, timeout=None):
        item = next(seq)
        if isinstance(item, Exception):
            raise item
        return _response(item)

    return fake


def _http_error(code, body=b"bad"):
    return urllib.error.HTTPError("http://comfy", code, "status", {}, io.BytesIO(body))


def _history(prompt_id):
    payload = {prompt_id: {"status": {"status_str": "success"}}}
    return json_bytes(payload)


def json_bytes(obj):
    return json.dumps(obj).encode("utf-8")


class ReadResponseTests(unittest.TestCase):
    def test_read_timeout_is_transient(self):
        req = urllib.request.Request("http://comfy/history/x")
        with patch.object(cc.urllib.request, "urlopen", side_effect=TimeoutError("read timed out")):
            with self.assertRaises(cc.ComfyRequestError) as ctx:
                cc._read_response(req, 15, "查询")
        err = ctx.exception
        self.assertTrue(err.transient)
        self.assertIsNone(err.status)
        self.assertIsInstance(err, RuntimeError)

    def test_connection_reset_is_transient(self):
        req = urllib.request.Request("http://comfy/history/x")
        reset = http.client.RemoteDisconnected("Remote end closed connection")
        with patch.object(cc.urllib.request, "urlopen", side_effect=reset):
            with self.assertRaises(cc.ComfyRequestError) as ctx:
                cc._read_response(req, 15, "查询")
        self.assertTrue(ctx.exception.transient)

    def test_http_status_classification(self):
        req = urllib.request.Request("http://comfy/history/x")
        for code, expected in ((400, False), (404, False), (429, True), (500, True), (503, True)):
            with self.subTest(code=code):
                with patch.object(cc.urllib.request, "urlopen", side_effect=_http_error(code)):
                    with self.assertRaises(cc.ComfyRequestError) as ctx:
                        cc._read_response(req, 15, "查询")
                self.assertEqual(ctx.exception.status, code)
                self.assertEqual(ctx.exception.transient, expected)

    def test_url_error_is_transient(self):
        req = urllib.request.Request("http://comfy/history/x")
        with patch.object(cc.urllib.request, "urlopen", side_effect=urllib.error.URLError("refused")):
            with self.assertRaises(cc.ComfyRequestError) as ctx:
                cc._read_response(req, 15, "查询")
        self.assertTrue(ctx.exception.transient)


class GetJsonTests(unittest.TestCase):
    def test_permanent_http_error_is_not_retried(self):
        with patch.object(cc.urllib.request, "urlopen", side_effect=_urlopen_sequence([_http_error(400)])), \
             patch.object(cc.time, "sleep") as sleep:
            with self.assertRaises(cc.ComfyRequestError) as ctx:
                cc._get_json("http://comfy/history/x", 5, "查询")
        self.assertFalse(ctx.exception.transient)
        sleep.assert_not_called()

    def test_invalid_json_is_not_retried(self):
        with patch.object(cc.urllib.request, "urlopen", side_effect=_urlopen_sequence([b"<html>"])), \
             patch.object(cc.time, "sleep") as sleep:
            with self.assertRaises(cc.ComfyRequestError) as ctx:
                cc._get_json("http://comfy/history/x", 5, "查询")
        self.assertFalse(ctx.exception.transient)
        sleep.assert_not_called()

    def test_transient_errors_are_retried(self):
        items = [urllib.error.URLError("refused"), TimeoutError("read timed out"), b'{"ok": true}']
        with patch.object(cc.urllib.request, "urlopen", side_effect=_urlopen_sequence(items)), \
             patch.object(cc.time, "sleep") as sleep:
            result = cc._get_json("http://comfy/history/x", 5, "查询")
        self.assertEqual(result, {"ok": True})
        self.assertEqual(sleep.call_count, 2)
        self.assertEqual([c.args[0] for c in sleep.call_args_list], [1.0, 2.0])

    def test_retries_stop_at_deadline(self):
        clock = {"t": 0.0}

        def fake_monotonic():
            clock["t"] += 1.0
            return clock["t"]

        with patch.object(cc.urllib.request, "urlopen", side_effect=TimeoutError("read timed out")), \
             patch.object(cc.time, "monotonic", side_effect=fake_monotonic), \
             patch.object(cc.time, "sleep") as sleep:
            with self.assertRaises(cc.ComfyDeadlineError):
                cc._get_json("http://comfy/history/x", 15, "查询", deadline=3.0)
        self.assertEqual(sum(c.args[0] for c in sleep.call_args_list), 1.0)


# Windows discovery would consume the mocked history response as system stats.
@patch.object(cc, "_endpoint_selected", True)
class WaitForCompletionTests(unittest.TestCase):
    def test_local_history_keeps_short_poll_and_remote_backs_off(self):
        for host, local in (("127.0.0.1", True), ("example.org", False)):
            with self.subTest(host=host), patch.object(cc, "endpoint", return_value=f"http://{host}:8188"), \
                 patch.object(cc, "_get_json", side_effect=[{}, {}, {}, {"job":{"status":{}}}]), \
                 patch.object(cc.time, "sleep") as sleep:
                cc.wait_for_completion("job")
                delays = [item.args[0] for item in sleep.call_args_list]
                self.assertEqual(delays[0], cc.POLL_INTERVAL_INITIAL)
                self.assertEqual(delays[-1] == delays[0], local)

    def test_read_timeout_does_not_abort_long_wait(self):
        pid = "prompt-1"
        items = [TimeoutError("read timed out"), _history(pid)]
        with patch.object(cc.urllib.request, "urlopen", side_effect=_urlopen_sequence(items)), \
             patch.object(cc.time, "sleep") as sleep:
            result = cc.wait_for_completion(pid)
        self.assertEqual(result["status"]["status_str"], "success")
        sleep.assert_called()

    def test_permanent_error_fails_immediately(self):
        with patch.object(cc.urllib.request, "urlopen", side_effect=_urlopen_sequence([b"<html>"])), \
             patch.object(cc.time, "sleep") as sleep:
            with self.assertRaises(cc.ComfyRequestError) as ctx:
                cc.wait_for_completion("prompt-1")
        self.assertFalse(ctx.exception.transient)
        sleep.assert_not_called()

    def test_deadline_error_is_distinct_from_read_timeout(self):
        with self.assertRaises(cc.ComfyDeadlineError) as ctx:
            cc.wait_for_completion("prompt-1", timeout_sec=0)
        self.assertNotIsInstance(ctx.exception, cc.ComfyRequestError)
        self.assertIsInstance(ctx.exception, TimeoutError)

    def test_poll_timeout_is_bounded_by_remaining_time(self):
        captured = {}

        def fake_get_json(url, timeout, operation, retries=cc.GET_RETRIES, deadline=None):
            captured["timeout"] = timeout
            raise cc.ComfyRequestError("stop", transient=False)

        with patch.object(cc.time, "monotonic", return_value=100.0), \
             patch.object(cc, "_get_json", side_effect=fake_get_json):
            with self.assertRaises(cc.ComfyRequestError):
                cc.wait_for_completion("prompt-1", timeout_sec=0.5)
        self.assertLessEqual(captured["timeout"], 0.5)
        self.assertGreater(captured["timeout"], 0)

    def test_retries_never_outlive_overall_deadline(self):
        clock = {"t": 0.0}

        def fake_monotonic():
            clock["t"] += 0.5
            return clock["t"]

        with patch.object(cc.urllib.request, "urlopen", side_effect=TimeoutError("read timed out")), \
             patch.object(cc.time, "monotonic", side_effect=fake_monotonic), \
             patch.object(cc.time, "sleep"):
            with self.assertRaises(cc.ComfyDeadlineError) as ctx:
                cc.wait_for_completion("prompt-1", timeout_sec=2)
        self.assertNotIsInstance(ctx.exception, cc.ComfyRequestError)
        self.assertLessEqual(clock["t"], 4.0)

    def test_node_error_is_permanent(self):
        payload = {"prompt-1": {"status": {"status_str": "error", "messages": ["boom"]}}}
        with patch.object(cc.urllib.request, "urlopen", side_effect=_urlopen_sequence([json_bytes(payload)])):
            with self.assertRaises(cc.ComfyRequestError) as ctx:
                cc.wait_for_completion("prompt-1")
        self.assertFalse(ctx.exception.transient)


if __name__ == "__main__":
    unittest.main()
