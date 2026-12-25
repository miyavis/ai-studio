"""A reviewed asset advances through explicit commands; the dashboard never writes."""
import contextlib
import io
import json
import unittest
from unittest.mock import Mock, patch

from ai_studio.cli.asset_tasks import main
from ai_studio.core.asset_tasks.flows import plan_flow
from ai_studio.core.asset_tasks.render import render_asset
from ai_studio.core.production import routing
from tests.integration import test_asset_flows_pipeline as fixtures


class AssetNextTests(unittest.TestCase):
    def setUp(self):
        fixtures.FlowPipelineTests.setUp(self)
        self.prod['asset_tasks']['requirements'] = [{
            'kind': 'prop', 'asset_id': 'book', 'prompt': 'A closed book', 'workflow': 'still',
        }]
        self.save()

    def attempt(self, *, lost_before_ack=False, lost_after_ack=False):
        plan = self.action()
        self.tid = plan['task_id']
        api = Mock()
        api.capabilities.return_value = {}
        api.submit.return_value = 'fake-job'
        api.wait.side_effect = lambda *_: {'outputs': {'8': {'images': [{'type': 'output',
            'filename': api.submit.call_args.args[0]['8']['inputs']['filename_prefix'] + '_00001_.png',
            'subfolder': ''}]}}}
        api.read_output.return_value = self.image
        if lost_before_ack:
            api.submit.side_effect = TimeoutError('lost POST acknowledgement')
        if lost_after_ack:
            api.wait.side_effect = TimeoutError('wait expired')
        with patch.object(routing, '_live_checks'):
            self.receipt = render_asset(self.root, self.tid, plan['render_plan_id'], client=api)
        self.aid = self.receipt['attempt_id']
        return self.receipt

    save = fixtures.FlowPipelineTests.save

    def action(self):
        before = {p.relative_to(self.root): p.read_bytes() for p in self.root.rglob('*') if p.is_file()}
        view = plan_flow(self.root)
        after = {p.relative_to(self.root): p.read_bytes() for p in self.root.rglob('*') if p.is_file()}
        self.assertEqual(after, before, 'flow must not write')
        return next((a for a in view['next_actions'] if a['stage'] == 'assets'), None)

    def run_action(self, action):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = main(action['argv'][3:])
        self.assertEqual(code, 0, out.getvalue())
        return json.loads(out.getvalue())

    def test_command_progression_reaches_registration(self):
        self.assertEqual(self.attempt()['status'], 'candidate', self.receipt)
        action = self.action()
        self.assertEqual(action['action'], 'review_candidate')
        review = self.run_action(action)
        action = self.action()
        self.assertEqual(action['action'], 'explicit_approve')
        self.assertEqual(action['argv'][4:], ['approve', self.tid, self.aid, review['approval_id']])
        self.assertEqual(action['review_path'], review['review_path'])
        self.run_action(action)
        action = self.action()
        self.assertEqual(action['action'], 'promote')
        self.assertEqual(action['argv'][4:], ['promote', self.tid, self.aid, review['approval_id']])
        self.run_action(action)
        action = self.action()
        self.assertEqual(action['action'], 'apply_promotion')
        self.assertEqual(action['argv'][4:], ['promote', self.tid, self.aid, review['approval_id'], '--apply'])
        self.assertNotIn('visual_assets', json.loads((self.root/'project.json').read_bytes()))
        self.assertTrue(self.run_action(action)['registered'])
        self.assertIsNone(self.action())

    def test_tampered_review_does_not_recommend_approval(self):
        self.assertEqual(self.attempt()['status'], 'candidate', self.receipt)
        review = self.run_action(self.action())
        (self.root / review['review_path']).write_bytes(b'replaced')
        self.assertEqual(self.action()['action'], 'inspect_ledger')

    def test_partial_valid_review_recommends_finishing_review(self):
        self.assertEqual(self.attempt()['status'], 'candidate', self.receipt)
        review = self.run_action(self.action())
        (self.root / review['review_path']).unlink()
        action = self.action()
        self.assertEqual(action['action'], 'review_candidate')
        self.run_action(action)
        self.assertEqual(self.action()['action'], 'explicit_approve')

    def test_submitted_suggests_recovery_without_render(self):
        got = self.attempt(lost_after_ack=True)
        self.assertEqual(got['status'], 'submitted', got)
        action = self.action()
        self.assertEqual(action['action'], 'recover_attempt')
        self.assertEqual(action['argv'][4:], ['recover', self.tid, self.aid, got['render_plan_id']])

    def test_unconfirmed_submission_requires_manual_inspection_without_argv(self):
        self.assertEqual(self.attempt(lost_before_ack=True)['status'], 'unconfirmed', self.receipt)
        action = self.action()
        self.assertEqual(action['action'], 'inspect_submission')
        self.assertNotIn('argv', action)

    def test_damaged_approval_after_preview_cannot_be_applied(self):
        self.assertEqual(self.attempt()['status'], 'candidate', self.receipt)
        review = self.run_action(self.action())
        self.run_action(self.action())
        self.run_action(self.action())
        (self.root / review['review_path']).with_name('approved.json').unlink()
        self.assertEqual(self.action()['action'], 'inspect_ledger')

    def test_legacy_interrupted_attempt_requires_manual_inspection(self):
        from ai_studio.core.asset_tasks.dag import plan_asset_dag
        from ai_studio.core.asset_tasks.ledger import reserve_attempt
        from ai_studio.core.asset_tasks.render import plan_asset_render
        task = plan_asset_dag(self.project)['tasks'][0]
        plan = plan_asset_render(self.root, task['task_id'])
        with reserve_attempt(self.root, task, route_id=plan['route']['route_id'],
                             dependency_pins=plan['dependency_pins']):
            pass  # v0.8.0 recorded the start before an ambiguous interruption.
        view = plan_flow(self.root)
        self.assertEqual(view['assets']['tasks'][0]['ledger_status'], 'interrupted')
        action = self.action()
        self.assertEqual(action['action'], 'inspect_submission')
        self.assertNotIn('argv', action)
