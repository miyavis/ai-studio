"""Offline CLI integration: the only fake is the local ComfyUI service."""
import contextlib
import hashlib
import io
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from PIL import Image

from ai_studio.cli import production
from tests.link_fixtures import linked_path


def history_for_graph(job, graph, node):
    prefix=graph[node]["inputs"]["filename_prefix"]
    return {"prompt":[0,job,graph,{}],"status":{"status_str":"success","completed":True},
            "outputs":{node:{"images":[{"type":"output","subfolder":"","filename":prefix+"_00001_.png"}]}}}


class Service:
    def __init__(self, png):
        self.png = png
        self.jobs = []

    def capabilities(self):
        return {'LoadImage': {'input': {'required': {'image': [['input.png']]}}, 'output': ['IMAGE', 'MASK']},
                'SaveImage': {'input': {'required': {'images': ['IMAGE'], 'filename_prefix': ['STRING']}},
                              'output': [], 'output_node': True}}

    def upload_image(self, path):
        return 'local-input.png'

    def submit(self, graph):
        self.jobs.append(graph)
        return 'mock-prompt-id'

    def wait(self, prompt_id):
        return history_for_graph(prompt_id,self.jobs[-1],'2')

    def read_output(self, entry):
        return self.png


class ProductionIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.graph = {'1': {'class_type': 'LoadImage', 'inputs': {'image': 'placeholder.png'}},
                      '2': {'class_type': 'SaveImage', 'inputs': {'images': ['1', 0], 'filename_prefix': 'test'}}}
        graph = json.dumps(self.graph).encode()
        (self.root/'workflow.json').write_bytes(graph)
        Image.new('RGB', (128, 128), '#6684a2').save(self.root/'frame.png')
        self.service = Service((self.root/'frame.png').read_bytes())
        self.project = {'production': {'enabled': True, 'routes': {'default': 'copy'}, 'workflows': {'copy': {
            'version': '1', 'path': 'workflow.json', 'sha256': hashlib.sha256(graph).hexdigest(),
            'bindings': {'ref_1': {'node': '1', 'input': 'image'}},
            'output': {'node': '2', 'key': 'images', 'media_type': 'image'}}}},
            'visual_assets': {'scenes': {'room': {'references': [{'approved': True, 'path': 'frame.png'}]}}},
            'resolution': [128, 128], 'width': 128, 'height': 128, 'fps': 24,
            'shots': [{'shot_id': 1, 'scene_id': 'room', 'duration': 2, 'duration_sec': 2}]}
        self.save()

    def save(self):
        (self.root/'project.json').write_text(json.dumps(self.project), encoding='utf-8')

    def cli(self, *args, ok=True):
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            code = production.main([str(self.root), *map(str, args)])
        result = json.loads(output.getvalue())
        if ok:
            self.assertEqual(0, code, result)
        else:
            self.assertNotEqual(0, code, result)
        return result

    def approve(self):
        plan = self.cli('plan')
        pid = plan['plan_id']
        view = self.cli('review', pid)
        self.assertIn('data:image/', (self.root/view['path']).read_text())
        self.cli('approve', pid)
        return pid

    def test_end_to_end_and_invalidation(self):
        pid = self.cli('plan')['plan_id']
        self.assertFalse((self.root/'output').exists())
        with patch('ai_studio.core.production.routing.LocalVisualClient', return_value=self.service):
            self.cli('render', 1, pid, ok=False)
            self.assertFalse(self.service.jobs)
            self.approve()
            receipt = self.cli('render', 1, pid)
            self.assertEqual(len(self.service.jobs), 1)
            self.assertEqual(receipt['artifact']['sha256'], hashlib.sha256(self.service.png).hexdigest())
            self.assertEqual(len(self.cli('qc', ok=False)['results']), 1)
            report = self.cli('report')
            self.assertEqual(report['attempt_counts']['rendered'], 1)
            Image.new('RGB', (128,128), 'white').save(self.root/'frame.png')
            self.cli('render', 1, pid, ok=False)
            self.assertNotEqual(self.cli('plan')['plan_id'], pid)
            self.assertEqual(len(self.service.jobs), 1)

    def test_bad_ids_and_disabled_project_do_not_write(self):
        self.cli('render', -1, '../bad', ok=False)
        self.cli('approve', '0'*64, ok=False)
        self.project['production']['enabled'] = False
        self.save()
        self.cli('plan', ok=False)
        self.assertFalse((self.root/'output').exists())

    def test_tampered_review_page_and_expired_project_refused(self):
        pid = self.approve()
        review = self.cli('review', pid)
        (self.root/review['path']).write_text('edited')
        with patch('ai_studio.core.production.routing.LocalVisualClient') as client:
            self.cli('render', 1, pid, ok=False)
            client.assert_not_called()
        self.project['title'] = 'changed'
        self.save()
        self.assertNotEqual(pid, self.cli('plan')['plan_id'])

    def test_actual_cli_invalid_argument_is_read_only(self):
        result = subprocess.run([sys.executable, '-m', 'ai_studio.cli.production', str(self.root), 'fake'], cwd=Path(__file__).resolve().parents[2], capture_output=True)
        self.assertEqual(result.returncode, 2)
        self.assertFalse((self.root/'output').exists())

    def test_finish_review_retry_and_actual_report(self):
        pid = self.approve()
        with patch('ai_studio.core.production.routing.LocalVisualClient', return_value=self.service):
            take1 = self.cli('render', 1, pid)
            take2 = self.cli('new-take', 1, pid)
        self.assertNotEqual(take1['artifact']['path'], take2['artifact']['path'])
        self.assertNotEqual(take1['attempt_id'], take2['attempt_id'])
        aid = take1['attempt_id']
        self.assertEqual(self.cli('qc', '--shot', 1, '--attempt', aid, ok=False)['results'][0]['attempt_id'], aid)
        self.cli('finish', 1, aid, 'deliver/panel.png', ok=False)
        self.assertFalse((self.root/'deliver').exists())
        self.cli('finish', 1, aid, 'output/production/blocked.png', '--accept-review', ok=False)
        self.cli('finish', 1, aid, 'deliver/panel.png', '--accept-review', '--width', 96, '--height', 96)
        with Image.open(self.root/'deliver/panel.png') as im:
            self.assertEqual((96,96), im.size)
        self.cli('finish', 1, aid, 'deliver/panel.png', '--accept-review', ok=False)
        rep = self.cli('report', '--finished-seconds', 60)
        self.assertEqual(rep['final_review']['exported_shots'], 1)
        self.assertEqual(rep['final_review']['retried_shots'], 1)
        self.assertEqual(rep['summary']['totals']['actual']['attempts'], 2)
        self.assertIsNone(rep['summary']['totals']['actual']['gpu_seconds'])
        self.assertGreater(rep['summary']['per_finished_minute']['actual_wall_seconds'], 0)
        self.assertIsNone(self.cli('report')['summary']['per_finished_minute'])
        self.cli('report', '--finished-seconds', 'nan', ok=False)

    def test_missing_capabilities_report_and_no_queue(self):
        pid = self.approve()
        with patch('ai_studio.core.production.routing.LocalVisualClient', return_value=self.service), patch.object(self.service, 'capabilities', return_value={}):
            self.cli('render', 1, pid, ok=False)
        self.assertFalse(self.service.jobs)
        self.assertEqual(self.cli('qc', ok=False)['status'], 'blocked')
        rep = self.cli('report')
        self.assertEqual(rep['summary']['totals']['actual']['attempts'], 1)
        self.assertEqual(rep['attempt_counts']['blocked'], 1)
        self.assertIsNone(rep['summary']['totals']['actual']['gpu_seconds'])

    def test_video_requires_reviewed_bound_storyboard_and_honors_legacy_gate(self):
        graph = {'1': self.graph['1'],
                 '2': {'class_type':'CreateVideo','inputs':{'images':['1',0],'fps':24}},
                 '3': {'class_type':'SaveVideo','inputs':{'video':['2',0], 'filename_prefix':'test'}}}
        blob = json.dumps(graph).encode()
        wf = self.project['production']['workflows']['copy']
        wf.update(sha256=hashlib.sha256(blob).hexdigest(), output={'node':'3','key':'videos','media_type':'video'})
        (self.root/'workflow.json').write_bytes(blob)
        self.save()
        plan = self.cli('plan', ok=False)
        self.assertIn('source', str(plan['shots'][0]['blocked_reasons']))
        del self.project['shots'][0]['scene_id']
        self.project['shots'][0]['production'] = {'assets': {'storyboard_frame':'frame.png'}}
        wf['bindings'] = {'source':{'node':'1','input':'image'}}
        self.project['quality'] = {'enabled':True, 'storyboard_review':True}
        self.save()
        from ai_studio.core.review.quality import CandidateStore, QualityPending, ensure_storyboard_review, approve_storyboard
        from ai_studio.core.review.storyboard import prepare_formal_storyboard
        store = CandidateStore(self.root)
        (self.root/'keyframes').mkdir()
        _, jobs = store.plan('image', 1, 'ctx', 42)
        selected = store.save('image', 1, jobs[0], self.root/'frame.png')
        store.select('image', 1, selected['id'])
        store.promote(selected, self.root/'keyframes/001.png')
        timing = self.root/'output/镜头时长.json'
        timing.write_text('[2]', encoding='utf-8')
        pid = self.approve()
        with patch('ai_studio.core.production.routing.LocalVisualClient') as service:
            pending = self.cli('render', 1, pid, ok=False)
            self.assertIn('approve-storyboard', pending['error'])
            service.assert_not_called()

        def approve_formal():
            try:
                ensure_storyboard_review(self.project, self.root)
            except QualityPending:
                pass
            snap = prepare_formal_storyboard(self.project, self.root, json.loads(timing.read_text(encoding='utf-8')))
            approve_storyboard(self.project, self.root, snap.review_id)
            return snap.review_id

        official_id = approve_formal()
        self.assertEqual(self.cli('plan')['shots'][0]['formal_storyboard']['review_id'], official_id)
        with patch('ai_studio.core.production.routing.LocalVisualClient', return_value=self.service), patch.object(self.service, 'capabilities', return_value={}) as caps:
            self.cli('render', 1, pid, ok=False)  # same image/time, reaches live preflight
            caps.assert_called_once()
        Image.new('RGB', (128,128), '#ffffff').save(self.root/'alternate.png')
        self.project['shots'][0]['production']['assets']['storyboard_frame'] = 'alternate.png'
        self.save()
        with patch('ai_studio.core.production.routing.LocalVisualClient') as service:
            mismatch = self.cli('plan', ok=False)
            self.assertIn('首帧', str(mismatch['shots'][0]['blocked_reasons']))
            self.cli('render', 1, mismatch['plan_id'], ok=False)
            service.assert_not_called()
        self.project['shots'][0]['production']['assets']['storyboard_frame'] = 'frame.png'
        self.save()
        timing.write_text('[3]', encoding='utf-8')
        self.assertNotEqual(official_id, approve_formal())  # the new window itself is approved
        with patch('ai_studio.core.production.routing.LocalVisualClient') as service:
            mismatch = self.cli('plan', ok=False)
            self.assertIn('帧窗', str(mismatch['shots'][0]['blocked_reasons']))
            self.cli('render', 1, pid, ok=False)
            service.assert_not_called()
        self.assertFalse(self.service.jobs)

    def test_render_refused_if_workflow_changes(self):
        pid = self.approve()
        with (self.root/'workflow.json').open('ab') as f:
            f.write(b' ')
        self.assertEqual(self.cli('plan',ok=False)['status'], 'blocked')
        with patch('ai_studio.core.production.routing.LocalVisualClient') as client:
            self.cli('render',1,pid,ok=False)
            client.assert_not_called()

    def test_output_symlink_refused(self):
        pid = self.cli('plan')['plan_id']
        with tempfile.TemporaryDirectory() as external:
            linked_path(self.root/'output', external)
            self.cli('review',pid,ok=False)
            self.assertFalse(list(Path(external).iterdir()))

    def test_plan_changed_during_live_preflight_is_not_submitted(self):
        pid = self.approve()
        caps = self.service.capabilities()
        def mutate():
            self.project['title'] = 'changed while checking server'
            self.save()
            return caps
        with patch('ai_studio.core.production.routing.LocalVisualClient', return_value=self.service), patch.object(self.service, 'capabilities', side_effect=mutate), patch.object(self.service, 'upload_image') as upload:
            self.cli('render', 1, pid, ok=False)
            upload.assert_not_called()
        self.assertFalse(self.service.jobs)

    def test_finish_rechecks_actual_transformed_file_before_publish(self):
        self.project['production']['qc'] = {'width':128, 'height':128}
        self.save()
        pid = self.approve()
        with patch('ai_studio.core.production.routing.LocalVisualClient', return_value=self.service):
            take = self.cli('render',1,pid)
        self.cli('finish',1,take['attempt_id'],'deliver/invalid.png','--width',64,'--height',64,'--accept-review',ok=False)
        self.assertFalse((self.root/'deliver/invalid.png').exists())
        self.assertEqual(self.cli('report')['final_review']['exported_shots'],0)
        finished = self.cli('finish',1,take['attempt_id'],'deliver/valid.png','--accept-review')
        self.assertEqual(finished['delivery_objective_status'],'pass')
        self.assertEqual(finished['result']['path'],'deliver/valid.png')

    def test_finish_revalidates_plan_before_atomic_publish(self):
        pid = self.approve()
        with patch('ai_studio.core.production.routing.LocalVisualClient', return_value=self.service):
            take = self.cli('render', 1, pid)
        from ai_studio.core.production.finish import finish_visual
        def changed(*args, **kwargs):
            result = finish_visual(*args, **kwargs)
            self.project['title'] = 'edited during export'
            self.save()
            return result
        with patch('ai_studio.core.production.finish.finish_visual', side_effect=changed):
            result = self.cli('finish',1,take['attempt_id'],'deliver/blocked.png','--accept-review',ok=False)
        self.assertIn('过期',result['error'])
        self.assertFalse((self.root/'deliver/blocked.png').exists())
        self.assertFalse((self.root/'output/production/finishes').exists())
