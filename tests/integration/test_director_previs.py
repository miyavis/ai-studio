import hashlib
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from PIL import Image

from ai_studio.core.director.previs import plan_previs, export_previs
from ai_studio.core.production.assets import plan_assets
from tests.unit.test_director_previs import CAM, SCENE


class PrevisExportTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.path = self.root / 'project.json'
        self.shot = {'shot_id':1, 'production':{'camera':dict(CAM), 'previs':dict(SCENE)}}
        self.data = {'production':{'enabled':True,'width':160,'height':96},'shots':[self.shot]}
        self.save()

    def save(self):
        self.path.write_text(json.dumps(self.data), encoding='utf-8')

    def test_plan_no_writes_and_export_is_immutable_hash_bound(self):
        original = self.path.read_bytes()
        p = plan_previs(self.root, 1)
        self.assertFalse((self.root/'output').exists())
        a = export_previs(self.root, 1)
        self.assertEqual(self.path.read_bytes(), original)
        self.assertEqual(a['intent_sha256'], p['intent_sha256'])
        self.assertEqual(json.loads((self.root/a['manifest_path']).read_bytes()),a)
        for key, val in a['artifacts'].items():
            path = self.root/val['path']
            self.assertEqual(hashlib.sha256(path.read_bytes()).hexdigest(),val['sha256'])
            with Image.open(path) as im:
                self.assertEqual((im.mode,im.size),('RGB',(160,96)))
        self.assertFalse(a['suggested_controls']['pose']['approved'])
        self.shot['production']['assets']={'controls':{'pose':a['suggested_controls']['pose']}}
        self.assertEqual(plan_assets(self.data,self.shot,self.root)['status'],'blocked')
        self.shot['production']['assets']['controls']['pose']=dict(a['suggested_controls']['pose'],approved=True)
        self.assertNotEqual(plan_assets(self.data,self.shot,self.root)['status'],'blocked')
        old = self.root / a['artifacts']['depth']['path']
        old.write_bytes(b'keep me')
        b = export_previs(self.root, 1)
        self.assertEqual(old.read_bytes(), b'keep me')
        self.assertNotEqual(b['manifest_path'], a['manifest_path'])
        self.assertEqual(a['intent_sha256'],b['intent_sha256'])
        self.assertEqual(a['artifacts']['pose']['sha256'],b['artifacts']['pose']['sha256'])
        self.shot['production']['camera']['focal_length_mm']=50
        self.save()
        self.assertNotEqual(plan_previs(self.root,1)['intent_sha256'],a['intent_sha256'])

    def test_missing_numeric_camera_and_duplicates_and_bad_id_fail_closed(self):
        for sid in (0, True, '../foo',2):
            with self.assertRaises(ValueError):
                export_previs(self.root,sid)
        self.shot['production']['camera']={'view':'side'}
        self.save()
        with self.assertRaises(ValueError):
            export_previs(self.root,1)
        self.data['shots'].append(self.shot)
        self.save()
        with self.assertRaises(ValueError):
            export_previs(self.root,1)
        self.assertFalse((self.root/'output').exists())

    def test_invisible_actor_flagged_and_pose_not_suggested(self):
        self.shot['production']['previs']={**SCENE,'actors':[dict(id='back',position=[0,-15,0])]}
        self.save()
        a=export_previs(self.root,1)
        hidden=next(v for v in a['visibility'] if v['id']=='back')
        self.assertEqual(hidden['visible_pixels'],0)
        self.assertIsNone(hidden['visible_bbox_xyxy'])
        self.assertTrue(any('back' in w for w in a['warnings']))
        self.assertEqual(set(a['suggested_controls']),{'depth'})
        self.shot['production']['previs']['objects']=[]
        self.save()
        with self.assertRaisesRegex(ValueError,'no geometry visible'):
            export_previs(self.root,1)

    def test_explicit_world_joint_key_order_does_not_change_control_digest(self):
        joints={'right_shoulder':[.2,0,1.35],'neck':[0,0,1.35],
                'left_shoulder':[-.2,0,1.35],'nose':[0,-.1,1.55]}
        self.shot['production']['previs']={**SCENE,'actors':[{'id':'A','joints':joints}]}
        self.save()
        a=export_previs(self.root,1)
        self.shot['production']['previs']['actors'][0]['joints']=dict(reversed(list(joints.items())))
        self.save()
        b=export_previs(self.root,1)
        self.assertEqual(a['intent_sha256'],b['intent_sha256'])
        self.assertEqual({k:v['sha256'] for k,v in a['artifacts'].items()},
                         {k:v['sha256'] for k,v in b['artifacts'].items()})

    def test_shot_canvas_precedence_and_fallback(self):
        self.shot['width']=320
        self.shot['production']['height']=192
        self.shot['production']['previs']={k:v for k,v in SCENE.items() if k!='canvas'}
        self.save()
        self.assertEqual(plan_previs(self.root,1)['intent']['previs']['canvas'],{'width':320,'height':192})

    def test_approved_binding_blocks_stale_intent_and_accepts_new_export(self):
        m=export_previs(self.root,1)
        settings=self.shot['production']
        controls={'pose':dict(m['suggested_controls']['pose'],approved=True)}
        settings['assets']={'controls':controls}
        check=lambda: plan_assets(self.data,self.shot,self.root)
        self.assertEqual(check()['status'],'ready')
        # Only the in-memory shot changes; using the on-disk project would pass incorrectly.
        settings['camera']['focal_length_mm']=65
        self.assertEqual(check()['status'],'blocked')
        settings['camera']['focal_length_mm']=CAM['focal_length_mm']
        settings['previs']['far']=25
        self.assertEqual(check()['status'],'blocked')
        settings['previs']['far']=SCENE['far']
        settings['width']=320
        self.assertEqual(check()['status'],'blocked')
        del settings['width']
        self.shot['shot_id']=2
        self.assertEqual(check()['status'],'blocked')
        self.shot['shot_id']=1
        settings['camera']['focal_length_mm']=50
        self.save()
        new=export_previs(self.root,1)
        controls['pose']=dict(new['suggested_controls']['pose'],approved=True)
        self.assertEqual(check()['status'],'ready')

    def test_approved_binding_rejects_tampered_or_missing_manifest(self):
        m=export_previs(self.root,1)
        spec=dict(m['suggested_controls']['pose'],approved=True)
        controls={'pose':spec}
        self.shot['production']['assets']={'controls':controls}
        check=lambda: plan_assets(self.data,self.shot,self.root)
        self.assertEqual(check()['status'],'ready')
        manifest=self.root/m['manifest_path']
        raw=manifest.read_bytes()
        for key,value in (('shot_id',2),('intent_sha256','f'*64),
                          ('intent',{}),('artifacts',{}),('suggested_controls',{}),
                          ('manifest_path','bogus/manifest.json')):
            manifest.write_text(json.dumps(dict(m,**{key:value})),encoding='utf-8')
            self.assertEqual(check()['status'],'blocked',key)
        manifest.write_bytes(raw)
        controls['pose']={'path':spec['path'],'approved':True}
        self.assertEqual(check()['status'],'blocked')
        controls['pose']=spec['path']
        self.assertEqual(check()['status'],'blocked')
        controls['pose']=spec
        manifest.unlink()
        self.assertEqual(check()['status'],'blocked')
        # Ordinary user-supplied controls do not acquire a new manifest requirement.
        (self.root/'custom.png').write_bytes((self.root/spec['path']).read_bytes())
        controls['pose']='custom.png'
        self.assertEqual(check()['status'],'ready')

    def test_binding_rejects_namespace_copies_and_linked_manifest(self):
        m=export_previs(self.root,1)
        spec=dict(m['suggested_controls']['pose'],approved=True)
        controls={'pose':spec}
        self.shot['production']['assets']={'controls':controls}
        check=lambda: plan_assets(self.data,self.shot,self.root)
        original=self.root/spec['path']
        fake=original.with_name('renamed.png')
        fake.write_bytes(original.read_bytes())
        controls['pose']=dict(spec,path=fake.relative_to(self.root).as_posix())
        self.assertEqual(check()['status'],'blocked')
        controls['pose']=spec
        alias=self.root/'alias'
        try:
            alias.symlink_to(original.parent,target_is_directory=True)
        except OSError:
            if os.name!='nt': raise
            proc=subprocess.run(['cmd','/c','mklink','/J',str(alias),str(original.parent)],
                                capture_output=True)
            self.assertEqual(proc.returncode,0)
        controls['pose']=dict(spec,path='alias/pose.png')
        self.assertEqual(check()['status'],'blocked')
        controls['pose']=spec
        manifest=self.root/m['manifest_path']
        other=self.root/'other.json'
        other.write_bytes(manifest.read_bytes())
        manifest.unlink()
        try:
            manifest.symlink_to(other)
        except OSError:
            if os.name!='nt': raise
            # Windows without symlink privilege still permits directory junctions;
            # reject reparse points of any kind in the manifest's place.
            folder=self.root/'other-dir'
            folder.mkdir()
            proc=subprocess.run(['cmd','/c','mklink','/J',str(manifest),str(folder)],
                                capture_output=True)
            self.assertEqual(proc.returncode,0)
        self.assertEqual(check()['status'],'blocked')

    def test_output_link_is_rejected(self):
        with tempfile.TemporaryDirectory() as out:
            try:
                (self.root/'output').symlink_to(out, target_is_directory=True)
            except OSError:
                if os.name != 'nt':
                    raise
                proc = subprocess.run(['cmd','/c','mklink','/J',str(self.root/'output'),out],
                                      capture_output=True)
                if proc.returncode:
                    self.skipTest('cannot create a symlink/junction')
            with self.assertRaises((ValueError, OSError)):
                export_previs(self.root, 1)
            self.assertEqual(list(Path(out).iterdir()), [])

    def test_cli_plan_only_exit_and_json(self):
        p=subprocess.run([sys.executable,'-m','ai_studio.cli.director',str(self.root),'previs','1','--plan-only'],
                         capture_output=True, text=True, encoding='utf-8')
        self.assertEqual(p.returncode,0,p.stderr)
        self.assertEqual(json.loads(p.stdout)['status'],'planned')
        self.assertFalse((self.root/'output').exists())
