"""Deterministic workbench mutations against synthetic, disposable projects."""
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch

from PIL import Image

from ai_studio.core.asset_tasks.dag import plan_asset_dag
from ai_studio.core.asset_tasks.ledger import finish_attempt, reserve_attempt, storage
from ai_studio.core.cache.render import fingerprint, stable_seed, workflow_signature
from ai_studio.core.comfy import client as comfy
from ai_studio.core.comfy.client import BASE_DIR
from ai_studio.core.comfy.runner.video_plan import plan_shot
from ai_studio.core.production import pipeline
from ai_studio.core.review import quality
from ai_studio.core.review.storyboard import prepare_formal_storyboard
from ai_studio.web.actions.service import ActionConflict, execute_action
from ai_studio.web.actions.project import REGISTRY_CLAIM
from ai_studio.web.jobs.records import PROJECT_CLAIM


class WebActionTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name).resolve()
        self.source = self.root / 'frame.png'
        Image.new('RGB', (64, 80), 'navy').save(self.source)
        self.project = {'title': 'Synthetic test', 'tts_enabled': False,
                        'custom': {'preserve': ['x', 1, None]}, 'quality': {'enabled': True},
                        'shots': [{'shot_id': 1, 'duration': 5,
                                   'keyframe_t2i_prompt': 'A crimson notebook rests on an oak table.',
                                   'h3_motion_prompt': 'A stationary shot of the notebook.',
                                   'author_custom': {'x': 2}}]}
        self.file = self.root / 'project.json'
        self.save()
        self.store = quality.CandidateStore(self.root)

    def save(self, *, bom=False):
        data = json.dumps(self.project, ensure_ascii=False, indent=1).encode()
        self.file.write_bytes((b'\xef\xbb\xbf' if bom else b'') + data)

    def revision(self):
        return hashlib.sha256(self.file.read_bytes()).hexdigest()

    def post(self, kind, **action):
        return execute_action(self.root, {'type': kind, 'revision': self.revision(), **action})

    def candidate(self, stage='preview'):
        shot = self.project['shots'][0]
        wf = BASE_DIR / 'workflows' / 'image' / 't2i_comic_api.json'
        sid, ctx, seed, params, *_ = quality._frame_context(
            self.project, shot, self.root / 'keyframes', 'comic', stage, self.store, workflow_signature(wf), None)
        _, jobs = self.store.plan(stage, sid, ctx, seed)
        return self.store.save(stage, sid, jobs[0], self.source, {**params, 'render': {'seed': jobs[0]['seed']}})

    def pick(self, row, **overrides):
        return self.post('quality_select', **{'stage': row['stage'], 'shot_id': row['shot_id'],
                         'candidate_id': row['id'], 'context': row['context'], 'request_attempt': 0,
                         'candidate_attempt': row['attempt'], 'sha256': row['sha256'], **overrides})

    def test_exact_edits_preserve_unknown_fields_and_backup_bom(self):
        self.save(bom=True)
        original = self.file.read_bytes()
        old = self.revision()
        response = self.post('edit_shot', shot_id=1, fields={
            'h3_motion_prompt': 'Gentle light glides across the closed notebook.', 'duration': 6,
            'quality_seeds': {'video': 216},
        })
        self.assertTrue(response['changed'])
        self.assertEqual(response['revision'], self.revision())
        self.assertNotEqual(response['revision'], old)
        self.assertEqual((self.root / response['project_backup']).read_bytes(), original)
        self.assertTrue(self.file.read_bytes().startswith(b'\xef\xbb\xbf'))
        after = json.loads(self.file.read_bytes().decode('utf-8-sig'))
        self.assertEqual(after['custom'], self.project['custom'])
        self.assertEqual(after['shots'][0]['author_custom'], {'x': 2})
        self.assertEqual(after['shots'][0]['quality_seeds'], {'video': 216})
        with self.assertRaises(ActionConflict):
            self.post('edit_shot', revision=old, shot_id=1, fields={'duration': 7})
        self.assertEqual(self.revision(), response['revision'])

    def test_extra_action_path_and_invalid_fields_do_not_modify_project(self):
        initial = self.file.read_bytes()
        for fields in ({'narration': 'x'}, {'duration': True}, {'duration': '5'},
                       {'duration': float('inf')}, {'duration': 121}, {'keyframe_t2i_prompt': ' '},
                       {'keyframe_end_t2i_prompt': '\x00'}, {'h3_motion_prompt': []},
                       {'quality_seeds': {'video': False}}, {'production': {'enabled': False}},
                       {'width': 800}, {'quality_seeds': {'video': 2**32}}):
            with self.subTest(fields=fields), self.assertRaises(ValueError):
                self.post('edit_shot', shot_id=1, fields=fields)
        with self.assertRaises(ValueError):
            self.post('edit_shot', shot_id=1, fields={'duration': 5}, path='../not-a-project')
        with self.assertRaises(ValueError):
            self.post('shell', command='not-an-operation')
        self.assertEqual(self.file.read_bytes(), initial)
        self.assertFalse((self.root / REGISTRY_CLAIM / 'backups').exists())

    def test_cross_process_native_registry_lock_and_web_job_claim(self):
        program = (
            'from pathlib import Path\nfrom ai_studio.core.asset_tasks.ledger import storage\n'
            'import sys\nwith storage.claim(Path(sys.argv[1]), sys.argv[2], create=True) as ok:\n'
            ' print(ok, flush=True)\n sys.stdin.readline()\n'
        )
        for lock in (REGISTRY_CLAIM, PROJECT_CLAIM):
            with subprocess.Popen([sys.executable, '-c', program, str(self.root), lock],
                                  stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True) as process:
                try:
                    self.assertEqual(process.stdout.readline().strip(), 'True')
                    with self.assertRaises(ActionConflict):
                        self.post('edit_shot', shot_id=1, fields={'duration': 8})
                finally:
                    process.communicate('\n', timeout=10)
        self.assertEqual(self.post('edit_shot', shot_id=1, fields={'duration': 8})['status'], 'updated')

    def test_external_edit_after_backup_is_not_overwritten(self):
        before = self.file.read_bytes()
        orig = storage.publish

        def change(root, rel, data, **kwargs):
            orig(root, rel, data, **kwargs)
            self.project['title'] = 'External author'
            self.save()

        with patch.object(storage, 'publish', side_effect=change):
            with self.assertRaises(ActionConflict):
                self.post('edit_shot', shot_id=1, fields={'duration': 6})
        self.assertEqual(json.loads(self.file.read_bytes())['title'], 'External author')
        backup = self.root / REGISTRY_CLAIM / 'backups' / (storage.sha(before) + '.project.json')
        self.assertEqual(backup.read_bytes(), before)
        self.assertEqual(list(self.root.glob('.workbench-project-*.tmp')), [])

    def test_selection_checks_current_attempt_and_media_sha(self):
        row = self.candidate()
        for values in ({'sha256': '0'*64}, {'context': '9'*24}, {'request_attempt': 1}):
            with self.subTest(values=values), self.assertRaises(ValueError):
                self.pick(row, **values)
        self.assertIsNone(self.store.selected('preview', 1))
        selected = self.pick(row)
        self.assertEqual(selected['candidate_id'], row['id'])
        self.assertEqual(self.store.selected('preview', 1)['sha256'], row['sha256'])
        self.assertFalse((self.root / 'keyframes' / '001.png').exists())

    def test_edit_invalidates_approval_and_does_not_silently_resurrect_after_revert(self):
        row = self.candidate()
        self.pick(row)
        first = self.project['shots'][0]['keyframe_t2i_prompt']
        newer = 'An open notebook in the window light.'
        for prompt in (newer, first):
            self.post('edit_shot', shot_id=1, fields={'keyframe_t2i_prompt': prompt})
            self.assertIsNone(self.store.selected('preview', 1))
        preserved = self.store.candidates('preview', 1)[0]
        self.assertEqual(preserved['id'], row['id'])
        # A real rerun can put the matching version back in context, not restore approval.
        self.store.plan('preview', 1, row['context'], row['seed'])
        self.assertIsNone(self.store.selected('preview', 1))
        self.pick(row)
        self.assertEqual(self.store.selected('preview', 1)['id'], row['id'])

    def test_external_edit_and_tampered_artifact_cannot_approve_stale_preview(self):
        row = self.candidate()
        self.project['shots'][0]['keyframe_t2i_prompt'] = 'A new prompt from the external editor.'
        self.save()
        with self.assertRaises(ActionConflict):
            self.pick(row)
        row['path'].write_bytes(b'not a PNG')
        with self.assertRaises(ValueError):
            self.pick(row)
        self.assertIsNone(self.store.selected('preview', 1))

    def test_manual_reference_approval_requires_exact_path_current_hash_and_no_generated_bypass(self):
        self.project['character_ref_image'] = self.source.name
        self.save()
        pin = storage.sha(self.source.read_bytes())
        for path, sha in (('different.png', pin), ('../frame.png', pin), (self.source.name, '0'*64)):
            with self.subTest(path=path, sha=sha), self.assertRaises(ValueError):
                self.post('quality_approve_reference', path=path, sha256=sha)
        self.assertFalse(self.store.reference_approved(self.source))
        self.assertEqual(self.post('quality_approve_reference', path=self.source.name, sha256=pin)['status'],
                         'approved')
        self.assertTrue(self.store.reference_approved(self.source))
        self.assertFalse((self.root / 'character_ref.png').exists())
        # A default file is permissible only while the core issue is manual reference review,
        # never as a replacement for choosing a generated anchor candidate.
        del self.project['character_ref_image']
        self.save()
        self.default_ref = self.root / 'character_ref.png'
        self.default_ref.write_bytes(self.source.read_bytes())
        self.store.plan('anchor', 0, 'a'*24, 26)
        with self.assertRaisesRegex(ValueError, '自动生成'):
            self.post('quality_approve_reference', path='character_ref.png', sha256=pin)

    def test_retry_request_binding_prevents_duplicate_increment(self):
        self.candidate()
        barrier = threading.Barrier(2)

        def run():
            barrier.wait(timeout=5)
            try:
                return self.post('quality_retry', stage='preview', shot_id=1,
                                 reason='composition', count=2, request_attempt=0)['request_attempt']
            except ActionConflict:
                return 'conflict'

        with ThreadPoolExecutor(max_workers=2) as poll:
            first, second = poll.submit(run), poll.submit(run)
            self.assertCountEqual([first.result(timeout=5), second.result(timeout=5)], [1, 'conflict'])
        self.assertEqual(self.store.request('preview', 1)['count'], 2)

    def test_current_history_requires_explicit_confirmation(self):
        row = self.candidate()
        self.post('quality_retry', stage='preview', shot_id=1,
                  reason='composition', count=1, request_attempt=0)
        with self.assertRaises(ValueError):
            self.pick(row, request_attempt=1)
        self.pick(row, request_attempt=1, from_history=True)
        self.assertEqual(self.store.selected('preview', 1)['sha256'], row['sha256'])

    def test_enabled_formal_workflow_blocks_legacy_quality_mutations(self):
        self.project['production'] = {'enabled': True, 'asset_tasks': {'enabled': True}}
        self.save()
        with self.assertRaisesRegex(ValueError, '旧流水线|旧候选'):
            self.post('quality_retry', stage='preview', shot_id=1, request_attempt=0,
                      reason='other', count=1)
        self.assertEqual(self.store.request('preview', 1)['attempt'], 0)

    def video_candidate(self, *, with_timing=True):
        ffmpeg = shutil.which('ffmpeg')
        if not ffmpeg:
            self.skipTest('no FFmpeg for silent video fixture')
        self.project.update(production_kind='comic', h3_backend='pika_h3_ref2va')
        self.save()
        self.pick(self.candidate())
        self.pick(self.candidate('image'))
        self.store.promote(self.store.selected('image', 1), self.root / 'keyframes/001.png')
        output = self.root / 'output'
        if with_timing:
            (output / '镜头时长.json').write_text('[5]', encoding='utf-8')
        wf = BASE_DIR / 'workflows' / 'video' / 'h3_pika_ref2va_api.json'
        plan = plan_shot(
            self.project['shots'][0], project=self.project, dur=5.0, video_mode='pika_ref2va',
            keyframes_dir=self.root/'keyframes', out_dir=output, quality_store=self.store,
            character_anchor='', character_ref_path=None, identity_image_sig='', wf_sig=workflow_signature(wf),
            refine_sig=fingerprint(json.dumps(comfy.REFINE_CFG, sort_keys=True, ensure_ascii=False)),
            reference_audio_path=None, reference_audio_relation={}, shot_audio_offset=0.0,
        )
        path = self.root / 'silent.mp4'
        subprocess.run([ffmpeg, '-v', 'error', '-f', 'lavfi', '-i',
                        f'color=blue:s=64x80:r={comfy.FPS}', '-frames:v', str(plan.frames),
                        '-an', '-c:v', 'mpeg4', str(path)], check=True, timeout=15)
        seed = stable_seed('quality-video', 1)
        _, jobs = self.store.plan('video', 1, quality.context_id(plan.fingerprint, seed), seed)
        return self.store.save('video', 1, jobs[0], path, plan.quality)

    def test_legacy_video_with_current_recipe_and_timing_is_approvable(self):
        row = self.video_candidate()
        chosen = self.pick(row)
        self.assertEqual(chosen['status'], 'selected')
        self.assertFalse((self.root / 'output' / 'shot_001.mp4').exists())
        (self.root / 'output' / '镜头时长.json').write_text('[4.5]', encoding='utf-8')
        with self.assertRaisesRegex(ValueError, '实际镜长'):
            self.pick(row)

    def test_legacy_video_without_current_timing_cannot_be_approved(self):
        row = self.video_candidate(with_timing=False)
        with self.assertRaisesRegex(ValueError, '缺少原生产线的实际镜长'):
            self.pick(row)
        self.assertIsNone(self.store.selected('video', 1))

    def test_storyboard_must_be_published_and_untampered_before_approval(self):
        self.project['quality']['storyboard_review'] = True
        self.save()
        self.pick(self.candidate())
        self.pick(self.candidate('image'))
        image = self.store.selected('image', 1)
        self.store.promote(image, self.root / 'keyframes' / '001.png')
        model = prepare_formal_storyboard(self.project, self.root)
        with self.assertRaises(ValueError):
            self.post('storyboard_approve', review_id=model.review_id)
        with self.assertRaises(quality.QualityPending):
            quality.ensure_storyboard_review(self.project, self.root)
        page = model.folder / 'index.html'
        original = page.read_bytes()
        page.write_bytes(b'<html>tampered</html>')
        with self.assertRaises(ValueError):
            self.post('storyboard_approve', review_id=model.review_id)
        page.write_bytes(original)
        approved = self.post('storyboard_approve', review_id=model.review_id)
        self.assertEqual(approved['status'], 'approved')
        self.post('edit_shot', shot_id=1, fields={'duration': 8})
        with self.assertRaises(ValueError):
            self.post('storyboard_approve', review_id=model.review_id)

    def test_explicit_storyboard_review_freezes_only_current_existing_timing_and_selected_frames(self):
        self.project['quality']['storyboard_review'] = True
        self.save()
        with self.assertRaisesRegex(ValueError, '缺少原生产线'):
            self.post('storyboard_review')
        timing = self.root / 'output' / '镜头时长.json'
        timing.write_text('[5]', encoding='utf-8')
        with self.assertRaisesRegex(ValueError, '缺少'):
            self.post('storyboard_review')
        self.pick(self.candidate())
        self.pick(self.candidate('image'))
        self.store.promote(self.store.selected('image', 1), self.root/'keyframes/001.png')
        from ai_studio.web.actions.storyboard import prepare_workbench_storyboard
        known_files = sorted(self.root.rglob('*'))
        planned = prepare_workbench_storyboard(self.root, self.project)
        self.assertEqual(known_files, sorted(self.root.rglob('*')))
        review = self.post('storyboard_review')
        self.assertEqual(review['review_id'], planned.review_id)
        self.assertEqual(review['status'], 'needs_review')
        self.assertFalse((self.store.directory/'storyboard.json').exists())
        image = review['evidence']['media'][0]
        self.assertEqual(image['sha256'], storage.sha((self.root/image['path']).read_bytes()))
        self.assertEqual(self.post('storyboard_approve', review_id=review['review_id'])['status'], 'approved')
        self.assertEqual(self.post('storyboard_review')['status'], 'approved')

    def test_production_review_returns_frozen_source_evidence_and_rejects_tamper(self):
        graph = json.dumps({'1': {'class_type': 'LoadImage', 'inputs': {'image': 'external.png'}},
                            '2': {'class_type': 'SaveImage', 'inputs': {'images': ['1', 0],
                                                                      'filename_prefix': 'test'}}}).encode()
        (self.root / 'workflow.json').write_bytes(graph)
        self.project['production'] = {'enabled': True, 'routes': {'default': 'copy'}, 'workflows': {'copy': {
            'version': '1', 'path': 'workflow.json', 'sha256': storage.sha(graph),
            'bindings': {'ref_1': {'node': '1', 'input': 'image'}},
            'output': {'node': '2', 'key': 'images', 'media_type': 'image'}}}}
        self.project['visual_assets'] = {'scenes': {'room': {'references': [{'approved': True, 'path': 'frame.png'}]}}}
        self.project['shots'][0]['scene_id'] = 'room'
        self.save()
        plan = pipeline.plan_project(self.root)
        self.assertEqual(plan['status'], 'ready', plan)
        pid = plan['plan_id']
        with self.assertRaises(ValueError):
            self.post('production_approve', plan_id=pid)
        review = self.post('production_review', plan_id=pid)
        facts, media = review['evidence']['facts'], review['evidence']['media']
        self.assertEqual(facts['plan_id'], pid)
        self.assertEqual(media[0]['sha256'], storage.sha(self.source.read_bytes()))
        page = self.root / review['review_path']
        baseline = page.read_bytes()
        page.write_bytes(b'bad')
        with self.assertRaises(ValueError):
            self.post('production_approve', plan_id=pid)
        page.write_bytes(baseline)
        self.assertEqual(self.post('production_approve', plan_id=pid)['status'], 'approved')
        self.project['title'] += ' revision change'
        self.save()
        with self.assertRaises(ValueError):
            self.post('production_approve', plan_id=pid)

    def test_authored_asset_edit_and_native_asset_evidence_approval_promotion(self):
        hero = {'kind': 'character', 'asset_id': 'hero', 'variant': {'view': 'front'}}
        book = {'kind': 'prop', 'asset_id': 'book', 'variant': {'state': 'closed'}}
        self.project['production'] = {'enabled': True, 'asset_tasks': {'enabled': True, 'requirements': [
            {**hero, 'prompt': 'First prompt'}, {**book, 'prompt': 'Notebook', 'depends_on': [hero]}]}}
        self.save()
        before = plan_asset_dag(self.project)
        task = next(row for row in before['tasks'] if row['asset_id'] == 'hero')
        task_id = task['task_id']
        with reserve_attempt(self.root, task, route_id='a'*64, dependency_pins={}) as start:
            attempt = start['attempt_id']
            receipt = finish_attempt(self.root, task, attempt, artifact={
                'path': self.source.name, 'sha256': storage.sha(self.source.read_bytes())})
        with self.assertRaises(ValueError):
            self.post('asset_approve', task_id=task_id, attempt_id=attempt, approval_id='9'*64)
        review = self.post('asset_review', task_id=task_id, attempt_id=attempt)
        app = review['approval_id']
        view = self.root / review['review_path']
        self.assertEqual(review['evidence']['media'][0]['sha256'], receipt['candidate']['sha256'])
        html = view.read_bytes()
        view.write_bytes(b'not frozen')
        with self.assertRaises(ValueError):
            self.post('asset_approve', task_id=task_id, attempt_id=attempt, approval_id=app)
        view.write_bytes(html)
        self.assertEqual(self.post('asset_approve', task_id=task_id, attempt_id=attempt,
                                   approval_id=app)['status'], 'approved')
        draft = self.post('asset_promote', task_id=task_id, attempt_id=attempt, approval_id=app, apply=False)
        self.assertFalse(draft['registered'])
        self.assertNotIn('visual_assets', json.loads(self.file.read_bytes()))
        final = self.post('asset_promote', task_id=task_id, attempt_id=attempt, approval_id=app, apply=True)
        self.assertTrue(final['registered'])
        edit = self.post('edit_asset_task', task_id=task_id, fields={'prompt': 'Current brief'})
        self.assertCountEqual(edit['invalidated_task_ids'], [row['task_id'] for row in before['tasks']])
        with self.assertRaises(ValueError):
            self.post('asset_promote', task_id=task_id, attempt_id=attempt, approval_id=app, apply=True)

    def test_hardlinked_project_source_or_ledger_is_rejected(self):
        with tempfile.TemporaryDirectory() as outside:
            external = Path(outside) / 'external.txt'
            original = self.file.read_bytes()
            external.write_bytes(original)

            def linked(dst):
                try:
                    os.link(external, dst)
                except OSError:
                    self.skipTest('filesystem does not provide hardlinks')

            self.file.unlink()
            linked(self.file)
            with self.assertRaisesRegex(ValueError, '单链接'):
                self.post('edit_shot', shot_id=1, fields={'duration': 6})
            self.assertEqual(external.read_bytes(), original)
            self.file.unlink()
            self.save()
            ref = self.root / 'unusual.png'
            linked(ref)
            self.project['shots'][0]['visual_ref_image'] = ref.name
            self.save()
            with self.assertRaisesRegex(ValueError, '单链接'):
                self.post('edit_shot', shot_id=1, fields={'duration': 6})
            ref.unlink()
            del self.project['shots'][0]['visual_ref_image']
            self.save()
            marker = self.store.stage_dir('preview', 1) / 'selected.json'
            marker.parent.mkdir(parents=True)
            linked(marker)
            with self.assertRaisesRegex(ValueError, '单链接'):
                self.post('quality_retry', stage='preview', shot_id=1, request_attempt=0, count=1, reason='other')
            self.assertEqual(self.store.request('preview', 1)['attempt'], 0)
            self.assertEqual(external.read_bytes(), original)

    def test_nested_unrelated_project_cannot_be_opened_as_a_dependency(self):
        child = self.root / 'assets' / 'unrelated'
        child.mkdir(parents=True)
        (child / 'project.json').write_text('{}', encoding='utf-8')
        Image.new('RGB', (64, 80), 'navy').save(child / 'ref.png')
        self.project['shots'][0]['visual_ref_image'] = 'assets/unrelated/ref.png'
        self.save()
        with self.assertRaisesRegex(ValueError, '嵌套工程'):
            self.post('edit_shot', shot_id=1, fields={'duration': 6})

    def test_core_quality_promotion_rejects_hardlinked_marker(self):
        self.pick(self.candidate())
        row = self.store.selected('preview', 1)
        outside = self.root / 'outside_marker.txt'
        outside.write_text('unrelated content', encoding='utf-8')
        marker = self.root / 'output' / 'review' / 'images' / '001.ok'
        marker.parent.mkdir(parents=True)
        try:
            os.link(outside, marker)
        except OSError:
            self.skipTest('filesystem does not provide hardlinks')
        dst = self.root / 'keyframes' / '001.png'
        with self.assertRaisesRegex(ValueError, '硬链接'):
            self.store.promote(row, dst, marker)
        self.assertEqual(outside.read_text(encoding='utf-8'), 'unrelated content')
        self.assertFalse(dst.exists())
        marker.unlink()
        self.store.promote(row, dst, marker)
        self.assertEqual(marker.read_text(encoding='utf-8'), row['sha256'])

    def test_formal_still_only_project_can_edit_bound_numbers_without_legacy_h3(self):
        path = BASE_DIR / 'workflows' / 'image' / 't2i_comic_api.json'
        workflow = (self.root / 'still.json')
        workflow.write_bytes(path.read_bytes())
        self.project.pop('quality')
        shot = self.project['shots'][0]
        del shot['h3_motion_prompt']
        shot['production'] = {'seed': 42}
        self.project['production'] = {'enabled': True, 'routes': {'default': 'still'}, 'workflows': {'still': {
            'version': '1', 'path': workflow.name, 'sha256': storage.sha(workflow.read_bytes()),
            'bindings': {'seed': {'node': '6', 'input': 'seed'},
                         'width': {'node': '5', 'input': 'width'},
                         'height': {'node': '5', 'input': 'height'}},
            'output': {'node': '8', 'key': 'images', 'media_type': 'image'}}}}
        self.save()
        self.post('edit_shot', shot_id=1, fields={'width': 768, 'height': 1024, 'seed': 742})
        saved = json.loads(self.file.read_bytes())['shots'][0]
        self.assertEqual((saved['width'], saved['height'], saved['production']['seed']), (768, 1024, 742))
        self.assertNotIn('seed', saved)
        for bad in ({'width': 766}, {'control_strength': 1.0}, {'seed': 2**63}):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                self.post('edit_shot', shot_id=1, fields=bad)

    def test_existing_registry_symlinks_cannot_receive_writes(self):
        with tempfile.TemporaryDirectory() as outside:
            try:
                (self.root / 'output').symlink_to(outside, target_is_directory=True)
            except OSError:
                self.skipTest('symbolic links unavailable')
            with self.assertRaises(ValueError):
                self.post('edit_shot', shot_id=1, fields={'duration': 6})
            self.assertEqual(list(Path(outside).iterdir()), [])
