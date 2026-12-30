"""Observe-only snapshot must never survive changed plan or evidence."""
import json
import unittest
from unittest.mock import patch
from tests.integration import test_director_011_delivery as fixtures
from ai_studio.core.production import pipeline
from ai_studio.core.production.runner.native import Native


class NativeObserveSnapshot(unittest.TestCase):
    setUp = fixtures.DirectorEndToEnd.setUp
    cli = fixtures.DirectorEndToEnd.cli
    save = fixtures.DirectorEndToEnd.save
    shot = fixtures.DirectorEndToEnd.shot
    init = fixtures.DirectorEndToEnd.init
    plan_and_approve = fixtures.DirectorEndToEnd.plan_and_approve
    fake = fixtures.DirectorEndToEnd.fake
    spec = {"kind":"comic", "output":{"destination":"output/fixture.mp4"}}

    def prepare(self, count=4, completed=3):
        self.init("comic", {"title":"Observe", "production":{"flow":{"scenes":[{"id":"s", "shot_ids":list(range(1,count+1))}]}}, "shots":[self.shot(i) for i in range(1,count+1)]})
        self.plan = self.plan_and_approve()
        self.client = self.fake("workflows/production_zimage_t2i_api.json")
        self.receipts = [pipeline.render_shot(self.root, i, self.plan["plan_id"], client=self.client) for i in range(1,completed+1)]

    def observe(self):
        return Native().observe(self.root, self.spec, [], None)

    def test_snapshot_builds_at_most_two_contexts_and_retains_qc(self):
        self.prepare()
        with patch.object(pipeline,"_context",wraps=pipeline._context) as context, patch.object(pipeline,"_inspect",wraps=pipeline._inspect) as inspect:
            step,state=self.observe()
        self.assertEqual(step.action,"render_shot", state)
        self.assertEqual(step.binding["shot_id"],4)
        self.assertEqual(inspect.call_count,3)
        self.assertEqual(context.call_count,2)
        self.assertTrue(all(call.kwargs.get("_reuse_asset_snapshot") for call in context.call_args_list))

    def test_changed_project_or_revoked_approval_during_qc_blocks(self):
        self.prepare()
        raw=self.path.read_bytes()
        approval=self.root/"output/production/reviews"/self.plan["plan_id"]/"approval.json"
        approved=approval.read_bytes()
        real=pipeline._inspect
        def run_with_mutation(mutate):
            def inspect(*args,**kwargs):
                result=real(*args,**kwargs)
                mutate()
                return result
            with patch.object(pipeline,"_inspect",side_effect=inspect):
                step,status=self.observe()
            self.assertIsNone(step,status)
            self.assertEqual(status["status"],"blocked")
        def edit():
            project=json.loads(raw)
            project["shots"][-1]["keyframe_t2i_prompt"] += " new shot"
            self.save(project)
        run_with_mutation(edit)
        self.path.write_bytes(raw)
        run_with_mutation(lambda: approval.unlink(missing_ok=True))
        approval.write_bytes(approved)
        self.assertEqual(self.observe()[0].binding["shot_id"],4)

    def test_receipt_and_artifact_mutations_during_scan_block(self):
        self.prepare()
        artifact=self.root/self.receipts[0]["artifact"]["path"]
        saved=artifact.read_bytes()
        receipt=self.root/"output/production/attempts"/self.plan["plan_id"]/"1"/self.receipts[0]["attempt_id"]/"result.json"
        raw=receipt.read_bytes()
        real=pipeline._inspect
        for target,data,original in [(artifact,b"tamper",saved),(receipt,b"{}",raw)]:
            def inspect(*args,**kwargs):
                result=real(*args,**kwargs)
                if args[2]["shot_id"]==2: target.write_bytes(data)
                return result
            with patch.object(pipeline,"_inspect",side_effect=inspect):
                step,status=self.observe()
            self.assertIsNone(step,status)
            self.assertEqual(status["status"],"blocked")
            target.write_bytes(original)
        self.assertEqual(len(self.client.jobs),3)
        self.assertEqual(self.observe()[0].binding["shot_id"],4)

    def test_historical_receipts_are_scanned_once_then_freshly_rechecked(self):
        self.prepare(count=2, completed=1)
        previous=self.plan['plan_id']
        project=json.loads(self.path.read_bytes())
        project['shots'][1]['keyframe_t2i_prompt']+=' revised'
        self.save(project)
        current=self.plan_and_approve()['plan_id']
        self.assertNotEqual(previous,current)
        with patch.object(pipeline,'_receipts',wraps=pipeline._receipts) as receipts:
            step,state=self.observe()
        self.assertEqual(step.action,'render_shot',state)
        self.assertEqual(step.binding['shot_id'],1)
        self.assertEqual(len(self.client.jobs),1)
        self.assertEqual([(call.args[1],call.args[2]) for call in receipts.call_args_list],
                         [(current,1),(previous,1),(current,1),(previous,1)])

    def test_historical_unresolved_same_or_changed_route_blocks_observation(self):
        self.prepare(count=2, completed=0)
        previous=self.plan['plan_id']
        with patch.object(self.client,'wait',side_effect=RuntimeError('timeout')):
            pending=pipeline.render_shot(self.root,1,previous,client=self.client)
        self.assertEqual(pending['status'],'submitted',pending)
        step,state=self.observe()
        self.assertEqual(step.action,'recover_shot',state)
        self.assertEqual(step.binding['attempt_id'],pending['attempt_id'])
        for shot_index in (1,0):
            project=json.loads(self.path.read_bytes())
            project['shots'][shot_index]['keyframe_t2i_prompt']+=' revised'
            self.save(project)
            plan=self.plan_and_approve()
            self.assertNotEqual(previous,plan['plan_id'])
            self.assertEqual(plan['shots'][0]['route']['route_id']==pending['route_id'],shot_index==1)
            step,state=self.observe()
            self.assertIsNone(step,state)
            self.assertEqual(state['status'],'blocked')
            self.assertIn('historical shot job unresolved',state['reason'])
            self.assertEqual(state['receipt']['attempt_id'],pending['attempt_id'])
        self.assertEqual(len(self.client.jobs),1)

    def test_historical_receipt_change_during_current_qc_blocks(self):
        self.prepare(count=2, completed=1)
        previous=self.plan['plan_id']
        old=self.receipts[0]['attempt_id']
        receipt=self.root/'output/production/attempts'/previous/'1'/old/'result.json'
        raw=receipt.read_bytes()
        project=json.loads(self.path.read_bytes())
        project['shots'][1]['keyframe_t2i_prompt']+=' revised'
        self.save(project)
        current=self.plan_and_approve()['plan_id']
        pipeline.render_shot(self.root,1,current,client=self.client)
        real=pipeline._inspect
        def inspect(*args,**kwargs):
            result=real(*args,**kwargs)
            receipt.write_bytes(b'{}')
            return result
        with patch.object(pipeline,'_inspect',side_effect=inspect):
            step,state=self.observe()
        self.assertIsNone(step,state)
        self.assertEqual(state['status'],'blocked')
        receipt.write_bytes(raw)
        self.assertEqual(self.observe()[0].binding['shot_id'],2)
        self.assertEqual(len(self.client.jobs),2)
