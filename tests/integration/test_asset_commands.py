"""Run asset candidate approval, promotion and per-shot gates with a fake visual service."""
import contextlib
import hashlib
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch
from PIL import Image
from ai_studio.cli.asset_tasks import main
from ai_studio.core.asset_tasks import gate
from ai_studio.core.asset_tasks.render import plan_asset_render,render_asset
from ai_studio.core.production import pipeline,routing


class AssetWorkflowTest(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory(); self.addCleanup(tmp.cleanup); self.root=Path(tmp.name)
        repo=Path(__file__).resolve().parents[2]
        self.hero={'kind':'character','asset_id':'hero','variant':{'view':'front'}}
        self.book={'kind':'prop','asset_id':'book','variant':{'state':'closed'}}
        self.project={'title':'Synthetic asset gate','production':{'enabled':True,'kind':'comic','fps':24,'width':64,'height':80,
            'routes':{'default':'still'},'workflows':{},'asset_tasks':{'enabled':True,'requirements':[
                {**self.hero,'prompt':'A fictional character front sheet','workflow':'still'},
                {**self.book,'prompt':'A closed book in matching style','workflow':'ref','depends_on':[self.hero]}]}},
            'shots':[{'shot_id':1,'duration':2,'cast':['hero'],'keyframe_t2i_prompt':'Hero waits',
                      'production':{'workflow':'ref','assets':{'characters':{'hero':{'view':'front'}}}}},
                     {'shot_id':2,'duration':2,'keyframe_t2i_prompt':'A book on a table','production':{'asset_tasks':{'props':[{'asset_id':'book','variant':{'state':'closed'}}]}}},
                     {'shot_id':3,'duration':2,'keyframe_t2i_prompt':'An empty path'}]}
        for key,source in [('still','t2i_comic_api.json'),('ref','production_qwen_ref_api.json')]:
            graph=json.loads((repo/'workflows/image'/source).read_text(encoding='utf-8-sig'))
            graph['5']['inputs'].update(width=64,height=80); graph['6']['inputs'].update(steps=4,seed=42)
            data=json.dumps(graph).encode(); (self.root/(key+'.json')).write_bytes(data)
            bindings={'prompt':{'node':'4','input':'prompt'},'width':{'node':'5','input':'width'},'height':{'node':'5','input':'height'},'seed':{'node':'6','input':'seed'}}
            if key=='ref': bindings['ref_1']={'node':'9','input':'image'}
            self.project['production']['workflows'][key]={'path':key+'.json','version':'test','sha256':hashlib.sha256(data).hexdigest(),'bindings':bindings,'output':{'node':'8','key':'images','media_type':'image'}}
        self.save(); buf=io.BytesIO(); Image.new('RGB',(64,80),'#b48251').save(buf,format='PNG'); self.data=buf.getvalue()

    def save(self): (self.root/'project.json').write_text(json.dumps(self.project),encoding='utf-8')
    def command(self,*parts):
        out=io.StringIO()
        with contextlib.redirect_stdout(out): rc=main([str(self.root),*map(str,parts)])
        value=json.loads(out.getvalue()); self.assertEqual(rc,0,value); return value

    def recover(self): return json.loads((self.root/'project.json').read_text(encoding='utf-8'))
    def ids(self): return {t['asset_id']:t['task_id'] for t in self.command('plan')['tasks']}
    def render(self,tid,color):
        pl=self.command('render-plan',tid); api=Mock()
        api.capabilities.return_value={}; api.upload_image.return_value='frozen.png'; api.submit.return_value='job'
        def completed(_):
            prefix=api.submit.call_args.args[0]['8']['inputs']['filename_prefix']
            return {'outputs':{'8':{'images':[{'type':'output','filename':prefix+'_00001_.png','subfolder':''}]}}}
        api.wait.side_effect=completed
        b=io.BytesIO(); Image.new('RGB',(64,80),color).save(b,format='PNG'); api.read_output.return_value=b.getvalue()
        with patch.object(routing,'_live_checks'):
            receipt=render_asset(self.root,tid,pl['render_plan_id'],client=api)
        self.assertEqual(receipt['status'],'candidate',receipt); return receipt

    def approval(self,tid,rec):
        rid=rec['attempt_id']; rv=self.command('review',tid,rid); ap=rv['approval_id']
        self.command('approve',tid,rid,ap); return rid,ap

    def test_gate_partial_approval_and_promotion_and_revocation(self):
        ids=self.ids(); self.assertEqual(len(ids),2)
        initial=pipeline.plan_project(self.root)
        self.assertEqual([r['status'] for r in initial['shots']],['blocked','blocked','ready'])
        self.assertEqual(plan_asset_render(self.root,ids['book'])['status'],'blocked')
        hero=self.render(ids['hero'],'#ab6239'); aid,approval=self.approval(ids['hero'],hero)
        draft=self.command('promote',ids['hero'],aid,approval); self.assertFalse(draft['registered'])
        self.assertEqual(pipeline.plan_project(self.root)['shots'][0]['status'],'blocked')
        old=(self.root/'project.json').read_bytes()
        applied=self.command('promote',ids['hero'],aid,approval,'--apply')
        self.assertTrue(applied['registered']); self.assertEqual((self.root/applied['project_backup']).read_bytes(),old)
        same=self.command('promote',ids['hero'],aid,approval,'--apply'); self.assertFalse(same['changed'])
        partial=pipeline.plan_project(self.root)
        self.assertEqual([r['status'] for r in partial['shots']],['ready','blocked','ready'],partial)
        book=self.render(ids['book'],'#2842a1'); aid2,ap2=self.approval(ids['book'],book)
        self.command('promote',ids['book'],aid2,ap2,'--apply')
        full=pipeline.plan_project(self.root); self.assertEqual(full['status'],'ready',full)
        pipeline.review_project(self.root,full['plan_id']); pipeline.review_project(self.root,full['plan_id'],approve=True)
        current=self.recover(); current['visual_assets']['characters']['hero']['references'][0]['approved']=False
        (self.root/'project.json').write_text(json.dumps(current),encoding='utf-8')
        revoked=pipeline.plan_project(self.root); self.assertEqual([r['status'] for r in revoked['shots']],['blocked','blocked','ready'])
        self.assertNotEqual(revoked['plan_id'],full['plan_id'])

    def test_ref_reachable_without_sampling_contribution_is_blocked(self):
        ids=self.ids(); h=self.render(ids['hero'],'#7945aa'); aid,ap=self.approval(ids['hero'],h)
        self.command('promote',ids['hero'],aid,ap,'--apply')
        project=self.recover(); path=self.root/'ref.json'; graph=json.loads(path.read_bytes())
        del graph['4']['inputs']['images.image_1']
        graph['10']={'class_type':'ImageBlend','inputs':{'image1':['7',0],'image2':['9',0],'blend_factor':0.0,'blend_mode':'normal'}}
        graph['8']['inputs']['images']=['10',0]
        data=json.dumps(graph).encode(); path.write_bytes(data)
        project['production']['workflows']['ref']['sha256']=hashlib.sha256(data).hexdigest()
        (self.root/'project.json').write_text(json.dumps(project),encoding='utf-8')
        plan=pipeline.plan_project(self.root)
        self.assertEqual(plan['shots'][0]['status'],'blocked',plan['shots'][0])

    def test_concurrent_edit_during_final_task_validation_is_not_overwritten(self):
        from ai_studio.core.asset_tasks import commands
        ids=self.ids(); h=self.render(ids['hero'],'#7945aa'); aid,ap=self.approval(ids['hero'],h)
        original=commands.load_project; edited=False
        def load(path):
            nonlocal edited
            if list(self.root.glob('.asset-registry-*.tmp')) and not edited:
                current=json.loads((self.root/'project.json').read_text(encoding='utf-8'))
                current['title']='concurrent edit must survive'
                (self.root/'project.json').write_text(json.dumps(current),encoding='utf-8')
                edited=True
            return original(path)
        with patch.object(commands,'load_project',side_effect=load):
            with self.assertRaisesRegex(ValueError,'并发变化|更改'):
                commands.candidate_action(self.root,ids['hero'],aid,'promote',ap,apply=True)
        self.assertTrue(edited)
        self.assertEqual(self.recover()['title'],'concurrent edit must survive')
        self.assertNotIn('visual_assets',self.recover())

    def test_approval_revoked_during_final_registration_does_not_mutate_project(self):
        from ai_studio.core.asset_tasks import commands
        ids=self.ids(); h=self.render(ids['hero'],'#7945aa'); aid,ap=self.approval(ids['hero'],h)
        original=commands.load_project; revoked=False; original_raw=(self.root/'project.json').read_bytes()
        def load(path):
            nonlocal revoked
            if list(self.root.glob('.asset-registry-*.tmp')) and not revoked:
                found=list((self.root/'output'/'asset_tasks').rglob('approved.json'))
                self.assertEqual(len(found),1,found); found[0].unlink(); revoked=True
            return original(path)
        with patch.object(commands,'load_project',side_effect=load):
            with self.assertRaisesRegex(ValueError,'approval|approved|review|provenance|批准'):
                commands.candidate_action(self.root,ids['hero'],aid,'promote',ap,apply=True)
        self.assertTrue(revoked)
        self.assertEqual((self.root/'project.json').read_bytes(),original_raw)

    def test_disk_revocation_during_direct_dispatch_blocks_before_upload(self):
        from ai_studio.core.production.assets import plan_assets
        ids=self.ids(); h=self.render(ids['hero'],'#7945aa'); aid,ap=self.approval(ids['hero'],h)
        self.command('promote',ids['hero'],aid,ap,'--apply')
        snapshot=self.recover(); shot=snapshot['shots'][0]; assets=plan_assets(snapshot,shot,self.root)
        route=routing.plan_route(snapshot,shot,self.root,assets); self.assertEqual(route['status'],'ready',route)
        api=Mock()
        def revoke():
            edited=self.recover(); edited['visual_assets']['characters']['hero']['references'][0]['approved']=False
            (self.root/'project.json').write_text(json.dumps(edited),encoding='utf-8'); return {}
        api.capabilities.side_effect=revoke; api.upload_image.return_value='frozen.png'; api.submit.side_effect=RuntimeError('unexpected submit')
        with patch.object(routing,'_live_checks'):
            out=routing.execute_route(snapshot,shot,self.root,assets,client=api,expected_route_id=route['route_id'])
        self.assertEqual(out['status'],'blocked',out); api.upload_image.assert_not_called(); api.submit.assert_not_called()


    def _same_card_tasks(self, order):
        from ai_studio.core.asset_tasks.flows.status import _registration_conflict
        self.hero['variant']={}
        outfit={'kind':'wardrobe','asset_id':'hero','variant':{'outfit':'navy'}}
        self.project['production']['asset_tasks']['requirements']=[
            {**self.hero,'prompt':'Fictional character base','workflow':'still'},
            {**outfit,'prompt':'Fictional character navy outfit','workflow':'still'}]
        self.project['shots'][0]['production']['assets']['characters']['hero']={}
        self.project['shots'][1].update(cast=['hero'],production={
            'workflow':'ref','assets':{'characters':{'hero':{'outfit':'navy'}}}})
        self.save()
        tasks={t['kind']:t for t in self.command('plan')['tasks']}
        self.assertEqual(set(tasks),{'character','wardrobe'})
        colors={'character':'#c8643b','wardrobe':'#283e64'}
        paths={}
        for kind in order:
            task=tasks[kind]; tid=task['task_id']
            self.assertFalse(_registration_conflict(self.recover(),task))
            rec=self.render(tid,colors[kind]); aid,ap=self.approval(tid,rec)
            applied=self.command('promote',tid,aid,ap,'--apply')
            self.assertTrue(applied['registered'])
            paths[kind]=applied['registry_entry']['reference']['path']
        plan=self.command('status')
        self.assertTrue(plan['all_approved'],plan)
        self.assertEqual({t['kind']:t['reference']['path'] for t in plan['tasks']},paths)
        refs=self.recover()['visual_assets']['characters']['hero']['references']
        self.assertEqual(len(refs),2)
        self.assertTrue(all(ref['approved'] for ref in refs))

    def test_base_and_wardrobe_promotions_coexist(self):
        self._same_card_tasks(('character','wardrobe'))

    def test_wardrobe_first_does_not_conflict_with_base_promotion(self):
        self._same_card_tasks(('wardrobe','character'))
