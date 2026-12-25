"""Planning deduplicates verification only inside one readonly plan."""
import unittest
from PIL import Image
from unittest.mock import patch

from ai_studio.core.asset_tasks import gate
from ai_studio.core.production import pipeline, routing
from tests.integration import test_asset_flows_pipeline as fixtures


class AssetPlanSnapshotTests(unittest.TestCase):
    def setUp(self):
        fixtures.FlowPipelineTests.setUp(self)
        self.imported_prop()

    save = fixtures.FlowPipelineTests.save
    imported_prop = fixtures.FlowPipelineTests.imported_prop

    def project_with_shots(self, count):
        self.project['shots'] = [{**self.project['shots'][0], 'shot_id': i} for i in range(1, count + 1)]
        self.prod['flow']['scenes'][0]['shot_ids'] = list(range(1, count + 1))
        self.save()

    def test_128_shots_validate_shared_asset_twice_with_one_dag(self):
        self.project_with_shots(128)
        with patch.object(gate, 'plan_asset_dag', wraps=gate.plan_asset_dag) as dag, \
             patch.object(gate, '_read_image', wraps=gate._read_image) as read:
            plan = pipeline.plan_project(self.root)
        self.assertEqual(plan['status'], 'ready', plan.get('blocked_reasons'))
        self.assertEqual(len(plan['shots']), 128)
        self.assertEqual((dag.call_count, read.call_count), (1, 2))
        self.assertFalse((self.root/'output').exists())

    def test_plan_id_and_route_contents_match_uncached_context(self):
        self.project_with_shots(2)
        self.assertEqual(pipeline.plan_project(self.root), pipeline._context(self.root)[2])

    def test_modified_approval_image_during_plan_fails_closed_and_no_cache_crosses_requests(self):
        self.project_with_shots(2)
        prior = pipeline.plan_project(self.root)
        self.assertEqual(prior['status'], 'ready')
        route = routing.plan_route
        def corrupt(*args, **kwargs):
            result = route(*args, **kwargs)
            if args[1]['shot_id'] == 1:
                Image.new('RGB', (64, 80), 'red').save(self.root/'book.png')
            return result
        with patch.object(routing, 'plan_route', side_effect=corrupt):
            with self.assertRaises((ValueError, pipeline.Blocked)):
                pipeline.plan_project(self.root)
        self.assertNotEqual(pipeline.plan_project(self.root)['status'], 'ready')
