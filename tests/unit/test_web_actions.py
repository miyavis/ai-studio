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
from ai_studio.web.reads.monitoring.records import PROJECT_CLAIM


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


    def candidate(self, stage='preview'):
        shot = self.project['shots'][0]
        wf = BASE_DIR / 'workflows' / 'image' / 't2i_comic_api.json'
        sid, ctx, seed, params, *_ = quality._frame_context(
            self.project, shot, self.root / 'keyframes', 'comic', stage, self.store, workflow_signature(wf), None)
        _, jobs = self.store.plan(stage, sid, ctx, seed)
        return self.store.save(stage, sid, jobs[0], self.source, {**params, 'render': {'seed': jobs[0]['seed']}})


    def test_core_quality_promotion_rejects_hardlinked_marker(self):
        row = self.candidate()
        self.store.select("preview", 1, row["id"])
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
