import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from ai_studio.core.asset_tasks.flows import flow_intent, plan_flow


class FlowTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory(); self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)
        self.project={'production':{'enabled':True,'kind':'mv','asset_tasks':{'enabled':True},
             'timeline':{'markers':[{'time':0.5,'label':'beat 1'},{'time':1,'label':'cut'}]},
             'flow':{'enabled':True,'mode':'mv','sections':[
                 {'id':'intro','start_seconds':0,'end_seconds':1},
                 {'id':'chorus','start_seconds':1,'end_seconds':2}]}},
             'shots':[{'shot_id':8,'duration':1},{'shot_id':2,'duration':1}]}

    def save(self):
        (self.root/'project.json').write_text(json.dumps(self.project),encoding='utf-8')

    def audio(self):
        # Opaque bytes, metadata is mocked. No audio is generated or reproduced.
        data=b'opaque owned fixture'; (self.root/'approved.wav').write_bytes(data)
        return {'path':'approved.wav','sha256':hashlib.sha256(data).hexdigest(),
                'approved':True,'offset_seconds':1,'duration_seconds':2}

    def animation(self):
        self.project['production']['kind']='comic'
        self.project['production']['flow']={'enabled':True,'mode':'animation',
             'scenes':[{'id':'entry','shot_ids':[2]},{'id':'exit','shot_ids':[8]}]}
        return self.project['production']['flow']

    def test_missing_mv_soundtrack_keeps_draft_sections_and_right_open_markers(self):
        intent=flow_intent(self.project,self.root)
        self.assertFalse(intent['formal_ready'])
        self.assertEqual(intent['status'],'needs_review')
        self.assertEqual([row['shot_id'] for row in intent['timeline']['shots']],[2,8])
        self.assertEqual([m['label'] for m in intent['timeline']['shots'][1]['markers']],['cut'])
        self.assertEqual(intent['timeline']['sections'][1]['shot_ids'],[8])

    def test_mv_valid_verified_source_and_revocation_are_distinct(self):
        flow=self.project['production']['flow']; flow['audio']=self.audio()
        with patch('ai_studio.core.director.dialogue._probe_audio_seconds',return_value=3) as probe:
            ready=flow_intent(self.project,self.root)
            self.assertTrue(ready['formal_ready'],ready)
            self.assertEqual(ready['soundtrack']['source_duration_seconds'],3)
            self.assertEqual(ready['soundtrack']['binding_status'],'advisory_only')
            probe.assert_called_once()
            flow['audio']['approved']=False
            blocked=flow_intent(self.project,self.root)
            self.assertFalse(blocked['formal_ready'])
            self.assertEqual(probe.call_count,1)

    def test_wrong_source_pin_and_uncovered_section_block(self):
        flow=self.project['production']['flow']; flow['audio']=self.audio()
        (self.root/'approved.wav').write_bytes(b'changed')
        with patch('ai_studio.core.director.dialogue._probe_audio_seconds') as probe:
            self.assertEqual(flow_intent(self.project,self.root)['status'],'blocked')
            probe.assert_not_called()
        flow.pop('audio'); flow['sections'][1]['start_seconds']=1.25
        self.assertEqual(flow_intent(self.project,self.root)['status'],'blocked')

    def test_authored_animation_scene_order_and_missing_dialogue(self):
        self.animation()
        ready=flow_intent(self.project,self.root)
        self.assertTrue(ready['formal_ready'],ready)
        self.assertEqual([s['id'] for s in ready['timeline']['scenes']],['entry','exit'])
        self.project['shots'][0]['narration']='Leave now.'
        blocked=flow_intent(self.project,self.root)
        self.assertFalse(blocked['formal_ready'])
        self.assertIn('dialogue',str(blocked['blocked_reasons']))

    def test_animation_voiceover_uses_authorized_audio_binding_only(self):
        self.animation(); audio=self.audio(); audio['duration_seconds']=0.5
        self.project['shots'][0]['production']={'dialogue':{'mode':'voiceover','speaker':'narrator',
            'audio':audio,'windows':[{'start_seconds':0,'end_seconds':0.4}]}}
        with patch('ai_studio.core.director.dialogue._probe_audio_seconds',return_value=3):
            intent=flow_intent(self.project,self.root)
        self.assertTrue(intent['formal_ready'],intent)
        dialogue=intent['timeline']['shots'][1]['dialogue']
        self.assertFalse(dialogue['mouth_visible']); self.assertEqual(dialogue['binding_status'],'advisory_only')
        self.project['shots'][0]['lip_sync']=True
        self.assertFalse(flow_intent(self.project,self.root)['formal_ready'])

    def test_legacy_unopted_and_mode_mismatch(self):
        self.project['production']['flow']['mode']='animation'
        self.assertEqual(flow_intent(self.project,self.root)['status'],'blocked')
        self.project['production']['flow']={'enabled':False}
        self.assertIsNone(flow_intent(self.project,self.root))
        self.project['production']['flow']={'enabled':0}
        self.assertEqual(flow_intent(self.project,self.root)['status'],'blocked')

    def test_assets_can_prepare_when_mv_visual_is_blocked_and_status_is_read_only(self):
        self.project['production']['asset_tasks']['requirements']=[{
            'kind':'prop','asset_id':'cup','required_by':[2]}]
        self.save(); result=plan_flow(self.root)
        self.assertEqual(result['visual']['status'],'blocked')
        self.assertEqual(result['assets']['counts']['pending'],1)
        self.assertTrue(any(a['stage']=='assets' for a in result['next_actions']))
        self.assertIsNone(result['assets']['metrics']['first_round_approval_rate'])
        self.assertFalse((self.root/'output').exists())

    def test_ready_editorial_and_empty_assets_cannot_invent_visual_receipts(self):
        self.animation(); self.save()
        result=plan_flow(self.root)
        self.assertEqual(result['assets']['status'],'ready')
        self.assertEqual(result['visual']['status'],'blocked')
        self.assertEqual(result['visual']['candidate_count'],0)
        self.assertFalse((self.root/'output').exists())
