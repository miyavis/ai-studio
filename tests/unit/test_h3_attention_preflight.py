"""One missing H3 dependency must never create a GPU dispatch intent."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from ai_studio.cli import comfy_doctor
from ai_studio.core.comfy import client, environment
from ai_studio.core.production import durable
from ai_studio.core.production.visual_route.outputs import LocalVisualClient

SAGE = 'MiniMaxH3MemoryEfficientSageAttentionPatch'
LOWVRAM = 'MiniMaxLowVRAMAttention'
ENDPOINT = 'http://127.0.0.1:8188'


def graph(node=SAGE):
    return {'16': {'class_type': node, 'inputs': {}},
            '7': {'class_type': 'SaveVideo', 'inputs': {'filename_prefix': 'production_' + 'a'*32, 'video': ['16', 0]}}}


class SageRuntimePreflightTests(unittest.TestCase):
    def test_runtime_failure_is_exact_and_a_newer_same_node_success_clears_it(self):
        error = "sageattention is not new enough version or could not determine CUDA architecture, cannot apply MiniMax H3 Memory Efficient Sage Attention Patch."
        job = 'sage-error'
        event = {'node_type': SAGE, 'node_id': '16', 'prompt_id': job, 'timestamp': 100,
                 'exception_type': 'RuntimeError', 'exception_message': error + '\n'}
        failed = {'prompt': [0, job, graph()], 'status': {'status_str': 'error', 'completed': False,
                  'messages': [['execution_error', event]]}}
        recovery = 'sage-success'
        success = {'prompt': [1, recovery, graph()], 'status': {'status_str': 'success', 'completed': True,
                   'messages': [['execution_success', {'prompt_id': recovery, 'timestamp': 200}]]},
                   'outputs': {'7': {'images': [{'filename': 'preview.mp4', 'type': 'output'}]}}}
        state = client._h3_sage_history_status
        self.assertEqual(state({job: failed}), 'observed_failed')
        self.assertEqual(state({job: failed, recovery: success}), 'observed_success')
        disconnected = graph()
        disconnected['7']['inputs'].pop('video')
        self.assertEqual(state({job: failed, recovery: success | {'prompt': [1, recovery, disconnected]}}),
                         'observed_failed')
        self.assertEqual(state({job: failed, recovery: success | {'prompt': [1, recovery, graph(LOWVRAM)]}}),
                         'observed_failed')
        self.assertEqual(state({}), 'unknown')  # freshly restarted or result evicted
        for variant in ({'node_id': '7'}, {'prompt_id': 'different-job'}, {'exception_message': 'out of memory'},
                        {'exception_type': 'ValueError'}, {'timestamp': True}):
            event2 = event | variant
            altered = failed | {'status': failed['status'] | {'messages': [['execution_error', event2]]}}
            self.assertEqual(state({job: altered}), 'unknown')
        self.assertEqual(state({str(i): failed for i in range(65)}), 'unknown')

    def test_history_probe_is_local_get_only_and_size_bounded(self):
        with patch.object(client, 'endpoint', return_value='https://remote.example:8188'), \
                patch.object(client, '_read_response') as read:
            self.assertEqual(client._h3_sage_runtime_status(), 'unknown')
            read.assert_not_called()
        with patch.object(client, 'endpoint', return_value=ENDPOINT), \
                patch.object(client, '_read_response', return_value=b'{}') as read:
            self.assertEqual(client._h3_sage_runtime_status(), 'unknown')
            req = read.call_args.args[0]
            self.assertEqual(req.get_method(), 'GET')
            self.assertEqual(req.full_url, ENDPOINT + '/history?max_items=64')
            self.assertLessEqual(read.call_args.kwargs['max_bytes'], 4 << 20)

    def test_observed_failure_blocks_before_intent_or_post(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(client, 'endpoint', return_value=ENDPOINT), \
                patch.object(client, '_h3_sage_runtime_status', return_value='observed_failed', create=True), \
                patch.object(client, 'queue_prompt', return_value='job-123') as post:
            root = Path(tmp)
            prefix = 'output/attempt'
            start = {'submission_protocol': 1}
            api = LocalVisualClient.__new__(LocalVisualClient)
            wrapped = durable.DispatchClient(api, root, prefix, start, {'node': '7', 'media_type': 'video', 'key': 'images'}, lambda: None)
            with self.assertRaisesRegex(ValueError, 'SageAttention.*lowvram-8'):
                wrapped.submit(graph())
            post.assert_not_called()
            self.assertIsNone(wrapped.intent)
            self.assertFalse((root / prefix / 'dispatch.json').exists())
            self.assertEqual(durable.unresolved(root, prefix, start)['status'], 'interrupted_before_dispatch')

    def test_lowvram_does_not_probe_and_uncertain_sage_is_not_blocked(self):
        for node, status, probes in ((LOWVRAM, 'observed_failed', 0), (SAGE, 'unknown', 1)):
            with self.subTest(node=node, status=status), tempfile.TemporaryDirectory() as tmp, \
                    patch.object(client, 'endpoint', return_value=ENDPOINT), \
                    patch.object(client, '_h3_sage_runtime_status', return_value=status, create=True) as probe, \
                    patch.object(client, 'queue_prompt', return_value='job-123') as post:
                root = Path(tmp)
                prefix = 'output/attempt'
                start = {'submission_protocol': 1}
                api = LocalVisualClient.__new__(LocalVisualClient)
                wrapped = durable.DispatchClient(api, root, prefix, start, {'node': '7', 'media_type': 'video', 'key': 'images'}, lambda: None)
                wf = graph(node)
                self.assertEqual(wrapped.submit(wf), 'job-123')
                post.assert_called_once_with(wf, preflight=False)
                self.assertEqual(probe.call_count, probes)
                self.assertEqual(durable.unresolved(root, prefix, start)['status'], 'submitted')

    def test_native_runner_needs_success_before_sage_dispatch_but_not_lowvram(self):
        from ai_studio.core.production.runner.native import _submitted_visual_client
        for node, status, should_block in ((SAGE, 'unknown', True), (SAGE, 'observed_success', False),
                                          (LOWVRAM, 'unknown', False)):
            with self.subTest(node=node, status=status), tempfile.TemporaryDirectory() as tmp, \
                    patch.object(client, 'endpoint', return_value=ENDPOINT), \
                    patch.object(client, 'output_dir', return_value=Path(tmp)), \
                    patch.object(client, '_h3_sage_runtime_status', return_value=status), \
                    patch.object(client, 'queue_prompt', return_value='job-123') as post:
                root = Path(tmp)
                prefix = 'output/attempt'
                start = {'submission_protocol': 1}
                api = _submitted_visual_client()
                wrapped = durable.DispatchClient(api, root, prefix, start,
                                                  {'node': '7', 'media_type': 'video', 'key': 'images'}, lambda: None)
                if should_block:
                    with self.assertRaisesRegex(ValueError, 'SageAttention.*lowvram-8'):
                        wrapped.submit(graph(node))
                    self.assertFalse((root / prefix / 'dispatch.json').exists())
                    post.assert_not_called()
                else:
                    self.assertEqual(wrapped.submit(graph(node)), 'job-123')
                    post.assert_called_once()

    def test_doctor_marks_sage_only_and_uses_one_probe_for_multiple_graphs(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            paths = [root / name for name in ('sage-a.json', 'sage-b.json', 'safe.json')]
            for path, node in zip(paths, (SAGE, SAGE, LOWVRAM)):
                path.write_text(json.dumps(graph(node)))
            caps = {node: {'input': {}} for node in (SAGE, LOWVRAM, 'SaveVideo')}
            layout = environment.Layout('explicit', None, None, root, 'configured')
            with patch.object(client, 'endpoint', return_value=ENDPOINT), \
                    patch.object(client, 'object_info', return_value=caps), \
                    patch.object(client, 'system_stats', return_value={}), \
                    patch.object(client, 'runtime_layout', return_value=layout), \
                    patch.object(client, '_h3_sage_runtime_status', return_value='observed_failed', create=True) as probe, \
                    patch.object(client, 'queue_prompt') as post:
                report = comfy_doctor.diagnose(paths)['workflows']
                self.assertEqual(report[str(paths[0])]['status'], 'blocked')
                self.assertEqual(report[str(paths[1])]['runtime_dependency']['status'], 'observed_failed')
                self.assertIn('lowvram-8', report[str(paths[0])]['runtime_dependency']['hint'])
                self.assertEqual(report[str(paths[2])]['status'], 'ready')
                probe.assert_called_once_with()
                post.assert_not_called()

    def test_doctor_local_unknown_is_unverified_not_ready(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            path = root / 'sage.json'
            path.write_text(json.dumps(graph()))
            layout = environment.Layout('explicit', None, None, root, 'configured')
            caps = {node: {'input': {}} for node in (SAGE, 'SaveVideo')}
            for endpoint, runtime, expected in ((ENDPOINT, 'unknown', 'needs_check'),
                                                  (ENDPOINT, 'observed_success', 'ready'),
                                                  ('https://remote.example', 'unknown', 'ready')):
                with self.subTest(endpoint=endpoint, runtime=runtime), \
                        patch.object(client, 'endpoint', return_value=endpoint), \
                        patch.object(client, 'object_info', return_value=caps), \
                        patch.object(client, 'system_stats', return_value={}), \
                        patch.object(client, 'runtime_layout', return_value=layout), \
                        patch.object(client, '_h3_sage_runtime_status', return_value=runtime):
                    item = comfy_doctor.diagnose([path])['workflows'][str(path)]
                    self.assertEqual(item['status'], expected)

    def test_direct_preflight_never_posts_after_verified_sage_failure(self):
        caps = {node: {'input': {}} for node in (SAGE, 'SaveVideo')}
        with patch.object(client, 'endpoint', return_value=ENDPOINT), \
                patch.object(client, 'object_info', return_value=caps), \
                patch.object(client, 'output_dir'), \
                patch.object(client, '_h3_sage_runtime_status', return_value='observed_failed', create=True), \
                patch.object(client, '_read_response', return_value=b'{"prompt_id":"fake"}') as post:
            with self.assertRaisesRegex(ValueError, 'SageAttention.*lowvram-8'):
                client.queue_prompt(graph())
            post.assert_not_called()


if __name__ == '__main__':
    unittest.main()
