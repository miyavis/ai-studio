"""Offline checks: authored silence only; no model/network job."""
import hashlib
import io
import json
from pathlib import Path
import tempfile
import unittest
import wave
from unittest.mock import patch

from PIL import Image

from ai_studio.core.comfy.runner.video_dialogue import plan_take, prepare_take, stage_take


class BindingTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        (self.root/'keyframes').mkdir()
        Image.new('RGB',(256,384)).save(self.root/'keyframes/001.png')
        self.source = self.root/'take.wav'
        with wave.open(str(self.source),'wb') as out:
            out.setparams((1,2,8000,0,'NONE','not compressed'))
            out.writeframes(bytes(32000))
        pin=hashlib.sha256(self.source.read_bytes()).hexdigest()
        self.spec={'mode':'dialogue','speaker':'kim','mouth_visible':True,
                   'audio':{'path':'take.wav','sha256':pin,'approved':True,'offset_seconds':0.25,
                            'duration_seconds':0.5},
                   'windows':[{'start_seconds':0.1,'end_seconds':0.4}]}
        self.project={'shots':[{'shot_id':1,'duration':1,'cast':['kim'],'production':{'dialogue':self.spec},
                                'h3_motion_prompt':'actor looks at camera'}]}
        self.save()

    def save(self):
        (self.root/'project.json').write_text(json.dumps(self.project))

    def test_bound_graph_and_byte_exact_reference(self):
        p=plan_take(self.root,1)
        self.assertFalse((self.root/'output').exists())
        row=prepare_take(self.root,1,p['plan_id'])
        base=self.root/row['bundle']
        g=json.loads((base/'graph_api.json').read_text())
        t=json.loads(g['12']['inputs']['timeline_data'])
        self.assertEqual(t['output']['audioMode'],'mute')
        self.assertNotIn('audio',g['6']['inputs'])
        audio=t['segments'][0]['refAudios'][0]['audioFile']
        self.assertEqual(t['batchWorkspaces']['r2v']['segments'][0],t['segments'][0])
        self.assertIn('0.1',t['segments'][0]['prompt'])
        with wave.open(str(base/'input'/audio),'rb') as handle:
            self.assertEqual(handle.getnframes(),4000)
            self.assertEqual(handle.readframes(4000),bytes(8000))
        self.assertEqual(row['clip_sha256'],hashlib.sha256((base/'input'/audio).read_bytes()).hexdigest())
        self.assertEqual(prepare_take(self.root,1,p['plan_id']),row)

    def test_changed_window_source_or_approval_refuses_old_plan(self):
        ident=plan_take(self.root,1)['plan_id']
        self.spec['audio']['offset_seconds']=0.5
        self.save()
        with self.assertRaises(ValueError):prepare_take(self.root,1,ident)
        self.spec['audio']['offset_seconds']=0.25
        self.spec['audio']['approved']=False
        self.save()
        with self.assertRaises(ValueError):prepare_take(self.root,1,ident)
        self.spec['audio']['approved']=True; self.save()
        self.source.write_bytes(b'changed')
        with self.assertRaises(ValueError):prepare_take(self.root,1,ident)

    def test_offscreen_and_silent_do_not_bind_mouth(self):
        for mode in ('voiceover','none'):
            self.spec['mode']=mode; self.spec['mouth_visible']=False
            if mode=='none':
                for key in ('speaker','audio','windows'): self.spec.pop(key)
            self.save()
            plan=plan_take(self.root,1)
            bundle=prepare_take(self.root,1,plan['plan_id'])
            g=json.loads((self.root/bundle['bundle']/'graph_api.json').read_text())
            self.assertFalse(json.loads(g['12']['inputs']['timeline_data'])['segments'][0]['refAudios'])
            self.assertEqual(bool(bundle['clip_sha256']),mode=='voiceover')

    def test_voiceover_stays_local(self):
        self.spec.update(mode='voiceover',mouth_visible=False);self.save()
        ident=plan_take(self.root,1)['plan_id']; prepare_take(self.root,1,ident)
        target=self.root/'comfy-input';target.mkdir()
        with patch('ai_studio.core.comfy.client.input_dir',return_value=target),patch('ai_studio.core.comfy.client.endpoint',return_value='http://127.0.0.1:8188'):
            stage_take(self.root,1,ident)
        self.assertEqual([p.suffix for p in target.iterdir()],['.png'])

    def test_no_staging_tampered_graph(self):
        ident=plan_take(self.root,1)['plan_id']
        bundle=prepare_take(self.root,1,ident)
        (self.root/bundle['bundle']/'graph_api.json').write_text('{}')
        with patch('ai_studio.core.comfy.client.input_dir') as target,self.assertRaises(ValueError):
            stage_take(self.root,1,ident)
        target.assert_not_called()

    def test_guard_legacy_and_no_implicit_speech(self):
        del self.project['shots'][0]['production']['dialogue'];self.save()
        with self.assertRaises(ValueError):plan_take(self.root,1)
        from ai_studio.core.director.dialogue import require_legacy_dialogue_safe
        require_legacy_dialogue_safe(self.project['shots'])
        self.project['shots'][0]['production']['dialogue']=self.spec
        with self.assertRaises(ValueError):require_legacy_dialogue_safe(self.project['shots'])

    def test_landscape_template_and_shape_are_pinned(self):
        Image.new('RGB',(384,256)).save(self.root/'keyframes/001.png')
        plan=plan_take(self.root,1)
        self.assertEqual((plan['width'],plan['height']),(384,256))
        result=prepare_take(self.root,1,plan['plan_id'])
        graph=json.loads((self.root/result['bundle']/'graph_api.json').read_text())
        self.assertEqual((graph['12']['inputs']['width'],graph['12']['inputs']['height']),(384,256))
        Image.new('RGB',(257,384)).save(self.root/'keyframes/001.png')
        with self.assertRaises(ValueError):plan_take(self.root,1)

    def test_partial_sample_rejected(self):
        self.spec['audio']['offset_seconds']=0.00001;self.save()
        with self.assertRaises(ValueError):plan_take(self.root,1)
