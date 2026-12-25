import contextlib
import hashlib
import io
import json
from pathlib import Path
import shutil
import subprocess
import unittest
from unittest.mock import patch

from tests.unit import test_dialogue_take_binding as fixtures
from ai_studio.core.comfy.runner.video_dialogue import plan_take,prepare_take,stage_take
from ai_studio.core.comfy.runner.video_dialogue_finish import finish_take,review_take
from ai_studio.cli.dialogue_take import main

@unittest.skipUnless(shutil.which('ffmpeg') and shutil.which('ffprobe'), 'requires FFmpeg/FFprobe')
class FinishTests(unittest.TestCase):
    def setUp(self):
        self.fixture=fixtures.BindingTests()
        self.fixture.setUp(); self.addCleanup(self.fixture.doCleanups)
        self.root=self.fixture.root
        p=plan_take(self.root,1);self.id=p['plan_id']; b=prepare_take(self.root,1,self.id)
        self.graph=json.loads((self.root/b['bundle']/'graph_api.json').read_text())
        self.out=self.root/'server';(self.out/'dialogue_take').mkdir(parents=True)
        self.name=self.id[:24]+'_00001_.mp4';self.file=self.out/'dialogue_take'/self.name
        subprocess.run(['ffmpeg','-loglevel','error','-f','lavfi','-i','color=black:s=256x384:r=24',
                        '-frames:v',str(p['render_frames']),'-an',str(self.file)],check=True)
        self.sha=hashlib.sha256(self.file.read_bytes()).hexdigest();self.job='12345678-aabb-4000-afef-123456789abc'
        self.history={self.job:{'status':{'completed':True,'status_str':'success'},
                                  'prompt':[1,self.job,self.graph,{},['7']],
                                  'outputs':{'7':{'images':[{'type':'output','subfolder':'dialogue_take',
                                                            'filename':self.name}]}}}}
        self.inputs=self.root/'server-input';self.inputs.mkdir()
        for target,val in [('ai_studio.core.comfy.client.endpoint','http://127.0.0.1:8188'),('ai_studio.core.comfy.client.output_dir',self.out),('ai_studio.core.comfy.client.input_dir',self.inputs),('ai_studio.core.comfy.client._get_json',self.history)]:
            p=patch(target,return_value=val); p.start(); self.addCleanup(p.stop)
        stage_take(self.root,1,self.id)

    def test_verified_real_media_and_idempotent_no_overwrite(self):
        result=finish_take(self.root,1,self.id,self.job,self.sha)
        self.assertEqual(result['status'],'candidate_needs_review')
        final=self.root/result['candidate']
        self.assertTrue(final.is_file())
        before=final.stat().st_mtime_ns
        self.assertEqual(finish_take(self.root,1,self.id,self.job,self.sha),result)
        self.assertEqual(final.stat().st_mtime_ns,before)
        final.write_bytes(b'tampered')
        with self.assertRaises(ValueError):finish_take(self.root,1,self.id,self.job,self.sha)
        self.assertEqual(final.read_bytes(),b'tampered')

    def test_modified_graph_or_video_pin_block(self):
        self.graph['12']['inputs']['seed']+=1
        with self.assertRaises(ValueError):finish_take(self.root,1,self.id,self.job,self.sha)
        self.graph['12']['inputs']['seed']-=1
        with self.assertRaises(ValueError):finish_take(self.root,1,self.id,self.job,'f'*64)

    def test_prepared_graph_tamper_blocks_before_history(self):
        folder=self.root/'output/dialogue_takes/001'/self.id
        (folder/'graph_api.json').write_text('{}')
        with patch('ai_studio.core.comfy.client._get_json') as get,self.assertRaises(ValueError):
            finish_take(self.root,1,self.id,self.job,self.sha)
        get.assert_not_called()

    def test_review_signals_never_self_approve(self):
        out=review_take(self.root,1,self.id,self.job,self.sha)
        self.assertEqual(out['status'],'needs_review')
        self.assertTrue(out['manual_review_required'])
        self.assertEqual(out['scope']['original_audio']['offset_seconds'],0.25)
        self.assertEqual(out['scope']['video_sha256'],self.sha)
        with self.assertRaises(ValueError):
            review_take(self.root,1,self.id,self.job,self.sha,roi={'video_sha256':'f'*64})

    def test_review_id_is_distinct_from_formal_repair_and_no_id_when_blocked(self):
        normal=review_take(self.root,1,self.id,self.job,self.sha)
        self.assertNotIn('lip_review_id',normal)
        self.assertFalse(normal['formal_repair_credential'])
        self.assertIn('take_review_id',normal)
        with patch('ai_studio.core.production.lip_sync_qc.inspect_lip_sync',return_value={'status':'blocked'}):
            blocked=review_take(self.root,1,self.id,self.job,self.sha)
        self.assertNotIn('take_review_id',blocked)
        self.assertEqual(blocked['take_scope_id'],normal['take_scope_id'])

    def test_scope_fails_when_actual_staged_inputs_differ(self):
        next(self.inputs.glob('opening_*.png')).write_bytes(b'wrong')
        with self.assertRaises(ValueError):review_take(self.root,1,self.id,self.job,self.sha)

    def test_output_wrong_dimensions_rejected(self):
        self.file.unlink()
        subprocess.run(['ffmpeg','-v','error','-f','lavfi','-i','color=black:s=32x32:r=24',
                        '-frames:v','39','-an',str(self.file)],check=True)
        self.sha=hashlib.sha256(self.file.read_bytes()).hexdigest()
        with self.assertRaises(ValueError):finish_take(self.root,1,self.id,self.job,self.sha)

    def test_real_cli_read_only_plan(self):
        out=io.StringIO()
        with contextlib.redirect_stdout(out):self.assertEqual(main([str(self.root),'plan','1']),0)
        self.assertEqual(json.loads(out.getvalue())['plan_id'],self.id)
