"""Flow orchestration against real approvals, with fake Comfy output only."""
import hashlib
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock,patch
from PIL import Image

from ai_studio.core.asset_tasks.flows import plan_flow
from ai_studio.core.production import pipeline,routing


class FlowPipelineTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory(); self.addCleanup(tmp.cleanup); self.root=Path(tmp.name)
        repo=Path(__file__).resolve().parents[2]
        graph=json.loads((repo/'workflows/image/t2i_comic_api.json').read_text(encoding='utf-8-sig'))
        graph['5']['inputs'].update(width=64,height=80)
        graph['6']['inputs'].update(steps=4,seed=42)
        graph=json.dumps(graph).encode(); (self.root/'still.json').write_bytes(graph)
        self.prod={'enabled':True,'kind':'comic','fps':24,'width':64,'height':80,'routes':{'default':'still'},
            'workflows':{'still':{'path':'still.json','version':'test','sha256':hashlib.sha256(graph).hexdigest(),
            'bindings':{'prompt':{'node':'4','input':'prompt'},'width':{'node':'5','input':'width'},
                        'height':{'node':'5','input':'height'},'seed':{'node':'6','input':'seed'}},
            'output':{'node':'8','key':'images','media_type':'image'}}},'asset_tasks':{'enabled':True},
            'flow':{'enabled':True,'mode':'animation','scenes':[{'id':'start','shot_ids':[1]}]}}
        self.project={'title':'Synthetic dual flow','production':self.prod,
            'shots':[{'shot_id':1,'duration':2,'keyframe_t2i_prompt':'An empty sketch',
                      'production':{'asset_tasks':{'props':[{'asset_id':'book'}]}}}]}
        self.save()
        b=io.BytesIO(); Image.new('RGB',(64,80),'#b48251').save(b,format='PNG'); self.image=b.getvalue()

    def save(self): (self.root/'project.json').write_text(json.dumps(self.project),encoding='utf-8')

    def imported_prop(self):
        (self.root/'book.png').write_bytes(self.image)
        self.project['visual_assets']={'props':{'book':{'references':[{
            'approved':True,'path':'book.png','sha256':hashlib.sha256(self.image).hexdigest()}]}}}
        self.save()

    def test_late_approval_unlocks_only_explicit_visual_review_and_verifies_real_receipts(self):
        pending=plan_flow(self.root)
        self.assertEqual(pending['visual']['status'],'blocked',pending)
        self.assertEqual(pending['assets']['counts'],{'pending':1})
        self.imported_prop(); ready=plan_flow(self.root)
        self.assertEqual(ready['assets']['counts'],{'approved':1})
        self.assertEqual(ready['visual']['approval_status'],'review_required',ready)
        pid=ready['visual']['plan_id']
        self.assertFalse((self.root/'output').exists())
        pipeline.review_project(self.root,pid)
        reviewed=plan_flow(self.root)
        self.assertEqual(reviewed['visual']['approval_status'],'awaiting_approval',reviewed)
        self.assertEqual(reviewed['next_actions'][-1]['action'],'explicit_approve')
        pipeline.review_project(self.root,pid,approve=True)
        approved=plan_flow(self.root)
        self.assertEqual(approved['visual']['candidate_count'],0)
        self.assertEqual(approved['next_actions'][-1]['action'],'render_approved_shot')
        api=Mock(); api.capabilities.return_value={}; api.submit.return_value='job'
        from tests.integration.test_production_integration import history_for_graph
        api.wait.side_effect=lambda job:history_for_graph(job,api.submit.call_args.args[0],'8')
        api.read_output.return_value=self.image
        with patch.object(routing,'_live_checks'):
            receipt=pipeline.render_shot(self.root,1,pid,client=api)
        self.assertEqual(receipt['status'],'rendered',receipt)
        view=plan_flow(self.root); self.assertEqual(view['visual']['candidate_count'],1,view)
        self.assertEqual(view['next_actions'][-1]['action'],'qc_candidate')
        (self.root/receipt['artifact']['path']).write_bytes(b'invalid')
        tampered=plan_flow(self.root)
        self.assertEqual(tampered['visual']['candidate_count'],0)
        self.assertEqual(tampered['visual']['shots'][0]['candidate_status'],'invalid_or_unchecked')

    def test_two_editorial_modes_use_same_assets_with_mv_source_gate(self):
        self.imported_prop(); animation=plan_flow(self.root)
        self.prod.update(kind='mv',flow={'enabled':True,'mode':'mv','sections':[
            {'id':'opening','start_seconds':0,'end_seconds':2}]},timeline={'markers':[{'time':1,'label':'beat'}]})
        self.save(); draft=plan_flow(self.root)
        self.assertEqual(draft['assets']['tasks'],animation['assets']['tasks'])
        self.assertFalse(draft['intent']['formal_ready']); self.assertEqual(draft['visual']['status'],'blocked')
        source=b'opaque approved source fixture'; (self.root/'sound.wav').write_bytes(source)
        self.prod['flow']['audio']={'path':'sound.wav','approved':True,'offset_seconds':0,'duration_seconds':2,
                                    'sha256':hashlib.sha256(source).hexdigest()}
        self.save()
        with patch('ai_studio.core.director.dialogue._probe_audio_seconds',return_value=2):
            mv=plan_flow(self.root)
        self.assertTrue(mv['intent']['formal_ready'],mv)
        self.assertEqual(mv['intent']['soundtrack']['binding_status'],'advisory_only')
        self.assertEqual(mv['assets']['tasks'],animation['assets']['tasks'])
        self.assertEqual(mv['visual']['approval_status'],'review_required',mv)

    def test_pending_asset_proposes_exact_offline_plan_and_detects_graph_drift(self):
        self.prod['asset_tasks']['requirements']=[{'kind':'prop','asset_id':'book',
            'prompt':'A closed book sketch','workflow':'still'}]
        self.save(); view=plan_flow(self.root)
        action=next(a for a in view['next_actions'] if a['stage']=='assets')
        self.assertEqual(action['action'],'render_plan',view)
        self.assertEqual(len(action['render_plan_id']),64)
        self.assertFalse((self.root/'output').exists())
        (self.root/'still.json').write_bytes(b'{}')
        changed=plan_flow(self.root)
        action=next(a for a in changed['next_actions'] if a['stage']=='assets')
        self.assertEqual(action['action'],'render_plan_blocked',changed)
        self.assertNotIn('render_plan_id',action)
        self.assertFalse((self.root/'output').exists())

    def test_flow_cli_and_direct_route_gate_refuse_missing_and_stale_source(self):
        import contextlib
        from ai_studio.cli.asset_tasks import main
        from ai_studio.core.production.assets import plan_assets
        self.imported_prop()
        self.prod.update(kind='mv',flow={'enabled':True,'mode':'mv','sections':[
            {'id':'opening','start_seconds':0,'end_seconds':2}]})
        self.save()
        shot=self.project['shots'][0]
        assets=plan_assets(self.project,shot,self.root)
        self.assertEqual(routing.plan_route(self.project,shot,self.root,assets)['status'],'blocked')
        self.assertEqual(pipeline.plan_project(self.root)['status'],'blocked')
        out=io.StringIO()
        with contextlib.redirect_stdout(out): code=main([str(self.root),'flow'])
        self.assertEqual(code,2); self.assertEqual(json.loads(out.getvalue())['visual']['status'],'blocked')
        source=b'opaque owned source'; path=self.root/'sound.wav'; path.write_bytes(source)
        self.prod['flow']['audio']={'path':'sound.wav','approved':True,'offset_seconds':0,'duration_seconds':2,
                                    'sha256':hashlib.sha256(source).hexdigest()}
        self.save()
        with patch('ai_studio.core.director.dialogue._probe_audio_seconds',return_value=2):
            valid=routing.plan_route(self.project,shot,self.root,assets)
            self.assertEqual(valid['status'],'ready',valid)
            out=io.StringIO()
            with contextlib.redirect_stdout(out): code=main([str(self.root),'flow'])
            view=json.loads(out.getvalue()); self.assertTrue(view['intent']['formal_ready'],view)
            self.assertEqual(view['visual']['approval_status'],'review_required',view)
            path.write_bytes(b'changed since plan')
            api=Mock()
            receipt=routing.execute_route(self.project,shot,self.root,assets,client=api,expected_route_id=valid['route_id'])
            self.assertEqual(receipt['status'],'blocked',receipt)
            api.submit.assert_not_called()
        self.assertFalse((self.root/'output').exists())
