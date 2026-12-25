"""No GPU/HTTP: the Comfy history fixture includes the exact originally queued graph."""
import copy
import io
import json
import unittest
from unittest.mock import Mock
from PIL import Image
from ai_studio.core.asset_tasks import render
from ai_studio.core.asset_tasks.commands import plan
from tests.integration import test_asset_render as fixtures


class RecoveryTests(unittest.TestCase):
    # Reuse setup, not the original test methods.
    setUp = fixtures.AssetRenderTest.setUp
    _workflow = fixtures.AssetRenderTest._workflow
    save = fixtures.AssetRenderTest.save
    tid = fixtures.AssetRenderTest.tid
    deps = fixtures.AssetRenderTest.deps
    client = fixtures.AssetRenderTest.client

    def job(self):
        self.t = self.tid()
        self.p = render.plan_asset_render(self.root, self.t)['render_plan_id']
        self.api = self.client()
        self.api.wait.side_effect = KeyboardInterrupt
        with self.assertRaises(KeyboardInterrupt):
            self.run_render()
        self.a = next(self.root.rglob('started.json')).parent.name
        self.graph = self.api.submit.call_args.args[0]
        prefix = self.graph['8']['inputs']['filename_prefix']
        self.hist = {'prompt':[1,'mock-prompt-id',self.graph,{},['8']],
                     'status': {'status_str':'success','completed':True},
                     'outputs': {'8':{'images':[{'type':'output','filename':prefix+'_00001_.png','subfolder':''}]}}}
        self.read = Mock()
        self.read.lookup.return_value = self.hist
        self.read.read_output.return_value = self.png

    def run_render(self):
        return render.render_asset(self.root, self.t, self.p, client=self.api)

    def recover(self):
        return render.recover_asset(self.root,self.t,self.a,self.p,client=self.read)

    def test_restart_can_find_accepted_job_and_recover_without_resubmitting_or_autoapproving(self):
        self.job()
        entry = plan(self.root,history=True)['tasks'][0]['history']
        self.assertEqual(entry['status'],'submitted',entry)
        self.assertEqual(entry['attempts'][0]['job_id'],'mock-prompt-id')
        self.assertEqual(self.run_render()['status'],'blocked')
        got=self.recover()
        self.assertEqual(got['status'],'candidate',got)
        self.assertEqual(self.recover(),got)
        self.assertEqual(self.run_render(),got)
        self.read.lookup.assert_called_once_with('mock-prompt-id')
        self.read.submit.assert_not_called()
        self.api.submit.assert_called_once()
        self.assertEqual(len(list(self.root.rglob('started.json'))),1)
        self.assertFalse(list(self.root.rglob('approved.json')))

    def test_history_must_bind_exact_job_graph_output_and_canvas(self):
        self.job()
        for key, bad in [('job','other'),('graph',{}),('filename','else_00001_.png'),
                          ('subfolder','another'),('count',2),('status','running')]:
            with self.subTest(key=key):
                hist=copy.deepcopy(self.hist); self.read.lookup.return_value=hist
                if key=='job': hist['prompt'][1]=bad
                elif key=='graph': hist['prompt'][2]=bad
                elif key=='status': hist['status']['status_str']=bad
                elif key=='count': hist['outputs']['8']['images'] *= bad
                else: hist['outputs']['8']['images'][0][key]=bad
                self.assertNotEqual(self.recover()['status'],'candidate')
        self.read.read_output.assert_not_called()
        self.read.lookup.return_value = self.hist
        buf=io.BytesIO(); Image.new('RGB',(32,32)).save(buf,format='PNG')
        self.read.read_output.return_value=buf.getvalue()
        self.assertNotEqual(self.recover()['status'],'candidate')
        self.assertFalse(list(self.root.rglob('candidate.*')))

    def test_explicit_render_after_timeout_is_not_a_second_submit(self):
        self.t = self.tid()
        self.p = render.plan_asset_render(self.root,self.t)['render_plan_id']
        self.api=self.client(); self.api.wait.side_effect=TimeoutError('busy')
        got=self.run_render()
        self.assertEqual(got['status'],'submitted',got)
        self.assertEqual(self.run_render()['status'],'blocked')
        self.api.submit.assert_called_once()

    def test_unconfirmed_post_never_reposts_or_recovers_an_unidentified_job(self):
        self.t=self.tid(); self.p=render.plan_asset_render(self.root,self.t)['render_plan_id']
        self.api=self.client(); self.api.submit.side_effect=TimeoutError('lost ack')
        got=self.run_render(); self.assertEqual(got['status'],'unconfirmed',got)
        self.a=got['attempt_id']; self.read=Mock()
        self.assertEqual(self.recover()['status'],'blocked')
        self.assertEqual(self.run_render()['status'],'blocked')
        self.api.submit.assert_called_once(); self.read.lookup.assert_not_called()

    def test_pending_or_revoked_job_never_publishes(self):
        self.deps(); self.job()
        self.read.lookup.return_value = None
        self.assertEqual(self.recover()['status'],'submitted')
        def revoke(_):
            self.project['visual_assets']['styles']['palette']['references'][0]['approved']=False
            self.save()
            return self.hist
        self.read.lookup.side_effect=revoke
        self.assertEqual(self.recover()['status'],'blocked')
        self.read.read_output.assert_not_called()
        self.assertFalse(list(self.root.rglob('result.json')))

    def test_positive_terminal_failure_allows_one_new_explicit_attempt(self):
        self.job()
        self.hist['status']={'status_str':'error','completed':False}
        self.assertEqual(self.recover()['status'],'failed')
        self.api.wait.side_effect=TimeoutError('next job pending')
        self.assertEqual(self.run_render()['status'],'submitted')
        self.assertEqual(self.api.submit.call_count,2)

    def test_tampered_receipts_and_cached_pixels_fail_closed(self):
        self.job()
        path=next(self.root.rglob('submitted.json')); raw=path.read_bytes()
        doc=json.loads(raw)
        doc['record']['job_id']='altered-job'
        from ai_studio.core.asset_tasks.ledger import storage
        path.write_bytes(storage.encoded(doc))
        self.assertEqual(self.recover()['status'],'blocked')
        self.read.lookup.assert_not_called()
        path.write_bytes(raw)
        got=self.recover(); self.assertEqual(got['status'],'candidate',got)
        (self.root/got['candidate']['path']).write_bytes(b'tampered')
        self.assertEqual(self.run_render()['status'],'blocked')
        self.assertEqual(self.recover()['status'],'blocked')
        self.api.submit.assert_called_once()

    def test_recovery_racing_render_or_recovery_only_uses_one_attempt(self):
        self.job()
        def while_fetching(job):
            self.assertEqual(self.recover()['status'],'blocked')
            self.assertEqual(self.run_render()['status'],'blocked')
            return self.hist
        self.read.lookup.side_effect=while_fetching
        self.assertEqual(self.recover()['status'],'candidate')
        self.api.submit.assert_called_once()
        self.read.lookup.assert_called_once()

    def test_legacy_wrong_size_never_promotes_and_old_correct_candidate_still_works(self):
        from ai_studio.core.asset_tasks import commands, ledger
        from ai_studio.core.asset_tasks.dag import plan_asset_dag
        from ai_studio.core.asset_tasks.ledger import storage
        task=plan_asset_dag(self.project)['tasks'][0]
        tid=task['task_id']; route=render.plan_asset_render(self.root,tid)['route']['route_id']
        for correct in (False,True):
            with self.subTest(correct=correct):
                name='fixture.png'
                if correct: (self.root/name).write_bytes(self.png)
                else: Image.new('RGB',(32,32)).save(self.root/name)
                artifact={'path':name,'sha256':storage.sha((self.root/name).read_bytes())}
                with ledger.reserve_attempt(self.root,task,route_id=route,dependency_pins={}) as start:
                    aid=start['attempt_id']
                    ledger.finish_attempt(self.root,task,aid,artifact=artifact)
                # Simulate a review+approval that v0.8.0 had already written.
                clean_task={k:v for k,v in task.items() if k not in ('workflow','workflow_sha256','prompt')}
                rv=ledger.review_candidate(self.root,clean_task,aid,dependency_pins={})
                ledger.approve_candidate(self.root,clean_task,aid,rv['approval_id'],dependency_pins={})
                if correct:
                    self.assertEqual(commands.candidate_action(self.root,tid,aid,'promote',rv['approval_id'])['status'],'promoted')
                else:
                    with self.assertRaisesRegex(ValueError,'dimensions|canvas'):
                        commands.candidate_action(self.root,tid,aid,'promote',rv['approval_id'])
                    promoted=ledger.promote_candidate(self.root,clean_task,aid,rv['approval_id'],dependency_pins={})
                    with self.assertRaisesRegex(ValueError,'dimensions|canvas'):
                        ledger.verify_promoted(self.root,task,promoted['registry_entry']['reference'],dependency_pins={})
                    self.project['visual_assets']={'props':{'cup':{'references':[promoted['registry_entry']['reference']]}}}
                    self.save()
                    state=plan(self.root)['tasks'][0]
                    self.assertEqual(state['status'],'stale',state)
                    self.assertIn('dimensions',state['reasons'][0])

    def test_new_seed_requires_new_explicitly_supplied_plan(self):
        import hashlib
        self.t=self.tid(); self.p=render.plan_asset_render(self.root,self.t)['render_plan_id']
        self.api=self.client()
        first=self.run_render()
        self.assertEqual(first['status'],'candidate',first)
        self.assertEqual(self.run_render(),first)
        wf=self.root/'image.json'
        graph=json.loads(wf.read_bytes()); graph['6']['inputs']['seed']+=1
        data=json.dumps(graph).encode(); wf.write_bytes(data)
        self.project['production']['workflows']['still']['sha256']=hashlib.sha256(data).hexdigest()
        self.save()
        self.assertEqual(self.run_render()['status'],'blocked')
        self.api.submit.assert_called_once()
        other=render.plan_asset_render(self.root,self.t)['render_plan_id']
        self.assertNotEqual(other,self.p)
        self.p=other
        changed=self.run_render()
        self.assertEqual(changed['status'],'candidate',changed)
        self.assertNotEqual(changed['attempt_id'],first['attempt_id'])
        self.assertEqual(self.api.submit.call_count,2)

    def test_submitted_receipt_written_before_wait_even_if_dependency_revoked_during_post(self):
        self.deps(); self.t=self.tid(); self.p=render.plan_asset_render(self.root,self.t)['render_plan_id']
        self.api=self.client()
        def revoke_and_ack(graph):
            self.project['visual_assets']['styles']['palette']['references'][0]['approved']=False
            self.save()
            return 'accepted-job'
        self.api.submit.side_effect=revoke_and_ack
        self.api.wait.side_effect=TimeoutError('interrupted')
        got=self.run_render()
        self.assertEqual(got['status'],'submitted',got)
        self.assertEqual(got['job_id'],'accepted-job')
        self.a=got['attempt_id']; self.read=Mock()
        self.assertEqual(self.recover()['status'],'blocked')
        self.read.lookup.assert_not_called()

    def test_old_interrupted_attempt_without_job_proof_is_not_reposted(self):
        from ai_studio.core.asset_tasks import ledger
        from ai_studio.core.asset_tasks.dag import plan_asset_dag
        task=plan_asset_dag(self.project)['tasks'][0]; self.t=task['task_id']
        pl=render.plan_asset_render(self.root,self.t); self.p=pl['render_plan_id']
        with ledger.reserve_attempt(self.root,task,route_id=pl['route']['route_id'],dependency_pins={}) as old:
            self.a=old['attempt_id']
        self.api=self.client(); self.read=Mock()
        self.assertEqual(self.run_render()['status'],'blocked')
        self.api.submit.assert_not_called()
        self.assertEqual(self.recover()['status'],'blocked')
        self.read.lookup.assert_not_called()

    def change_budget(self,budget):
        self.project['production']['asset_tasks']['max_attempts']=budget
        self.save()
        return render.plan_asset_render(self.root,self.t)['render_plan_id']

    def test_recovery_and_dedup_survive_budget_only_change(self):
        self.job()
        latest=self.change_budget(4)
        self.assertNotEqual(latest,self.p)
        # The new plan cannot be substituted for the original explicit receipt ID.
        self.assertEqual(render.recover_asset(self.root,self.t,self.a,latest,client=self.read)['status'],'blocked')
        self.read.lookup.assert_not_called()
        # Already-paid jobs can complete even when the current budget is exhausted.
        latest=self.change_budget(1)
        self.assertEqual(render.render_asset(self.root,self.t,latest,client=self.api)['status'],'blocked')
        done=self.recover()
        self.assertEqual(done['status'],'candidate',done)
        self.assertEqual(self.recover(),done)
        self.assertEqual(render.render_asset(self.root,self.t,latest,client=self.api),done)
        increased=self.change_budget(5)
        self.assertEqual(render.render_asset(self.root,self.t,increased,client=self.api),done)
        self.api.submit.assert_called_once()
        self.read.lookup.assert_called_once_with('mock-prompt-id')

    def test_budget_edit_during_post_cannot_discard_accepted_result(self):
        self.t=self.tid(); self.p=render.plan_asset_render(self.root,self.t)['render_plan_id']
        self.api=self.client()
        def submit(_graph):
            self.change_budget(4)
            return 'mock-prompt-id'
        self.api.submit.side_effect=submit
        got=self.run_render()
        self.assertEqual(got['status'],'candidate',got)
        self.assertEqual(render.render_asset(self.root,self.t,self.change_budget(1),client=self.api),got)
        self.api.submit.assert_called_once()

    def test_recovery_still_refuses_dependency_change_even_with_budget_edit(self):
        self.deps(); self.job(); self.change_budget(4)
        from hashlib import sha256
        Image.new('RGB',(64,80),'#42aa66').save(self.root/'palette.png')
        pin=self.project['visual_assets']['styles']['palette']['references'][0]
        pin['sha256']=sha256((self.root/'palette.png').read_bytes()).hexdigest()
        self.save()
        self.assertEqual(self.recover()['status'],'blocked')
        self.read.lookup.assert_not_called()

    def test_successful_remote_job_with_transient_output_io_is_recoverable(self):
        self.t=self.tid(); self.p=render.plan_asset_render(self.root,self.t)['render_plan_id']
        self.api=self.client()
        self.api.read_output.side_effect=FileNotFoundError('Comfy output not yet visible')
        got=self.run_render()
        self.a=got['attempt_id']
        self.assertEqual(got['status'],'submitted',got)
        self.assertEqual(self.run_render()['status'],'blocked')
        self.read=Mock(); self.read.read_output.return_value=self.png
        self.read.lookup.return_value={'prompt':[1,'mock-prompt-id',self.api.submit.call_args.args[0],{},['8']],
            'status':{'status_str':'success','completed':True},'outputs':self.api.wait.return_value['outputs']}
        self.read.read_output.side_effect=PermissionError('temporary lock')
        self.assertEqual(self.recover()['status'],'blocked')
        self.assertEqual(self.run_render()['status'],'blocked')
        self.read.read_output.side_effect=None
        recovered=self.recover()
        self.assertEqual(recovered['status'],'candidate',recovered)
        self.assertEqual(self.run_render(),recovered)
        self.api.submit.assert_called_once()

    def test_interruption_after_partial_route_file_still_recovers_without_overwriting(self):
        self.job()
        prefix=self.graph['8']['inputs']['filename_prefix']
        folder=next(self.root.rglob('started.json')).parent.parent.parent
        partial=folder/'renders'/prefix[len('production_'):]/'candidate.png'
        partial.parent.mkdir(parents=True,exist_ok=False)
        partial.write_bytes(b'partial route write')
        got=self.recover()
        self.assertEqual(got['status'],'candidate',got)
        self.assertEqual(partial.read_bytes(),b'partial route write')
        self.assertEqual((self.root/got['candidate']['path']).read_bytes(),self.png)
        self.api.submit.assert_called_once()
