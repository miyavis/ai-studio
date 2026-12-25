"""CLI authorization boundary for dialogue and video QA (no media generation)."""
import contextlib
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from ai_studio.cli.production import main
from ai_studio.core.production import pipeline


class DialogueVideoCommands(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(); self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.pid = 'a' * 64; self.rid = 'b' * 64; self.aid = 'c' * 32
        self.dialogue = {'status':'ready','mode':'dialogue','speaker':'hero','mouth_visible':True,
                         'audio':{'path':'voice.wav','sha256':'d'*64,'approved':True,'offset_seconds':1,'duration_seconds':2},
                         'windows':[{'start_seconds':0.2,'end_seconds':1.8}]}
        self.row = {'shot_id':2,'shot':{'shot_id':2,'production':{'continuity':{'group':'scene'}}},
                    'route':{'route_id':self.rid,'media_type':'video','director_camera':{'camera':{'movement':'locked'}}},
                    'dialogue':self.dialogue}
        self.previous = {'shot_id':1,'shot':{'shot_id':1,'production':{'continuity':{'group':'scene'}}},
                         'route':{'route_id':'f'*64,'media_type':'video'}}
        self.plan = {'plan_id':self.pid,'status':'ready','shots':[self.previous,self.row]}
        self.candidate = {'attempt_id':self.aid,'shot_id':2,'status':'rendered','plan_id':self.pid,
                          'route_id':self.rid,'artifact':{'path':'candidate.mp4','sha256':'e'*64,'kind':'video'}}
        self.prior = {'attempt_id':'f'*32,'shot_id':1,'status':'rendered','plan_id':self.pid,
                      'route_id':'f'*64,'artifact':{'path':'prev.mp4','sha256':'1'*64,'kind':'video'}}
        def receipts(root,pid,sid): return [self.candidate] if sid == 2 else [self.prior]
        for name,kwargs in [('_context',{'return_value':(self.root,{},self.plan)}),('_review',{}),
                            ('_receipts',{'side_effect':receipts}),('_artifact',{'return_value':self.root/'candidate.mp4'})]:
            active=patch.object(pipeline,name,**kwargs); setattr(self,name,active.start()); self.addCleanup(active.stop)

    def invoke(self,*args):
        output=io.StringIO()
        with contextlib.redirect_stdout(output): code=main([str(self.root),*map(str,args)])
        return code,json.loads(output.getvalue())

    def test_lip_qc_only_approved_current_video_and_pinned_windows(self):
        with patch('ai_studio.core.production.lip_sync_qc.inspect_lip_sync',return_value={'status':'ready'}) as fn:
            rc,result=self.invoke('lip-qc',2,self.aid)
            self.assertEqual(rc,0,result)
            self.assertEqual(fn.call_args.args[1],self.candidate['artifact'])
            self.assertEqual(fn.call_args.args[2],self.dialogue['audio'])
            self.assertEqual(fn.call_args.kwargs['window']['speech_windows'],[[0.2,1.8]])
            self._review.side_effect=pipeline.Blocked('approval revoked')
            rc,_=self.invoke('lip-qc',2,self.aid)
            self.assertEqual(rc,2); self.assertEqual(fn.call_count,1)

    def test_video_qc_adjacent_group_only(self):
        with patch('ai_studio.core.production.video_continuity.inspect_video_continuity',return_value={'status':'ready'}) as fn:
            rc,result=self.invoke('video-qc',2,self.aid); self.assertEqual(rc,0,result)
            self.assertEqual(fn.call_args.kwargs['previous'],self.prior['artifact'])
            self.previous['shot']['production']['continuity']['group']='different'
            rc,result=self.invoke('video-qc',2,self.aid); self.assertEqual(rc,0,result)
            self.assertIsNone(fn.call_args.kwargs['previous'])

    def test_mouth_apply_requires_same_candidate_and_callback(self):
        patch_input=json.dumps({'path':'patch.mkv','sha256':'1'*64,'approved':True})
        mask=json.dumps({'path':'mask.png','sha256':'2'*64,'approved':True})
        params=['--patch',patch_input,'--mask',mask,'--start-frame','2','--end-frame','5']
        with patch('ai_studio.core.production.mouth_repair.plan_mouth_repair',return_value={'status':'ready','repair_id':'3'*64}) as plan_fn, \
                patch('ai_studio.core.production.mouth_repair.apply_mouth_repair',return_value={'status':'applied'}) as apply_fn:
            rc,result=self.invoke('mouth-repair-plan',2,self.aid,*params); self.assertEqual(rc,0,result)
            self.assertEqual(plan_fn.call_args.args[1],self.candidate)
            apply_fn.assert_not_called()
            rc,result=self.invoke('mouth-repair-apply',2,self.aid,'3'*64,*params); self.assertEqual(rc,0,result)
            self.assertEqual(apply_fn.call_args.kwargs['expected_repair_id'],'3'*64)
            self.assertTrue(callable(apply_fn.call_args.kwargs['validate_current']))
            self._review.side_effect=pipeline.Blocked('revoked')
            rc,_=self.invoke('mouth-repair-apply',2,self.aid,'3'*64,*params); self.assertEqual(rc,2)
            self.assertEqual(apply_fn.call_count,1)


class DialoguePlanWiring(unittest.TestCase):
    def test_opt_in_review_and_standalone_director_without_audio_or_render(self):
        import hashlib
        from PIL import Image
        from ai_studio.cli.director import main as director_main
        from ai_studio.core.project.schema import validate_project
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            graph={'1':{'class_type':'LoadImage','inputs':{'image':'x.png'}},
                   '2':{'class_type':'SaveImage','inputs':{'images':['1',0],'filename_prefix':'x'}}}
            data=json.dumps(graph).encode(); (root/'wf.json').write_bytes(data)
            Image.new('RGB',(128,128),'#745c40').save(root/'ref.png')
            shot={'shot_id':1,'scene_id':'room','duration':2,'h3_motion_prompt':'A quiet empty room.'}
            project={'production':{'enabled':True,'routes':{'default':'copy'},'workflows':{'copy':{
                'version':'1','path':'wf.json','sha256':hashlib.sha256(data).hexdigest(),
                'bindings':{'ref_1':{'node':'1','input':'image'}},'output':{'node':'2','key':'images','media_type':'image'}}}},
                'visual_assets':{'scenes':{'room':{'references':[{'approved':True,'path':'ref.png'}]}}},'shots':[shot]}
            path=root/'project.json'; path.write_text(json.dumps(project),encoding='utf-8')
            old=pipeline.plan_project(root); self.assertNotIn('dialogue_review',old)
            shot['production']={'dialogue':{'mode':'none'}}
            path.write_text(json.dumps(project),encoding='utf-8')
            plan=pipeline.plan_project(root); self.assertEqual(plan['status'],'ready',plan)
            self.assertEqual(plan['shots'][0]['route']['route_id'],old['shots'][0]['route']['route_id'])
            self.assertNotEqual(plan['plan_id'],old['plan_id'])
            self.assertEqual(plan['dialogue_review']['shots'][0]['binding_status'],'advisory_only')
            review=pipeline.review_project(root,plan['plan_id'])
            self.assertIn('advisory_only',(root/review['path']).read_text(encoding='utf-8'))
            out=io.StringIO()
            with contextlib.redirect_stdout(out): code=director_main([str(root),'dialogue','1'])
            self.assertEqual(code,0); self.assertEqual(json.loads(out.getvalue())['mode'],'none')
            with self.assertRaisesRegex(ValueError,'dialogue|legacy'):
                validate_project(project,camera_template='off',prompt_lint='off',video_mode='pika_ref2va')
