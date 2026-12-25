"""Approved asset registry is the only source of gate readiness."""
import hashlib
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from PIL import Image
from ai_studio.core.asset_tasks import gate


def fixture(root):
    Image.new('RGB',(32,32),'#c8643b').save(root/'hero.png')
    digest=hashlib.sha256((root/'hero.png').read_bytes()).hexdigest()
    ref={'path':'hero.png','sha256':digest,'approved':True,'view':'front'}
    project={'production':{'enabled':True,'asset_tasks':{'enabled':True}},'visual_assets':{'characters':{'hero':{'references':[ref]}}},
             'shots':[{'shot_id':1},{'shot_id':2}]}
    task={'task_id':'a'*64,'fingerprint':'b'*64,'kind':'character','asset_id':'hero','variant':{'view':'front'},
          'required_by':[1],'affected_shots':[1],'dependencies':[]}
    dep={'task_id':'c'*64,'fingerprint':'d'*64,'kind':'prop','asset_id':'book','variant':{},'required_by':[2],
         'affected_shots':[2],'dependencies':[task['task_id']]}
    dag={'enabled':True,'status':'ready','tasks':[task,dep],'shot_requirements':[
        {'shot_id':1,'task_ids':[task['task_id']],'reference_task_ids':[task['task_id']]},
        {'shot_id':2,'task_ids':[dep['task_id']],'reference_task_ids':[]}], 'blocked_reasons':[]}
    return project,dag,ref

class TaskGateTests(unittest.TestCase):
    def test_import_pin_approved_and_unrelated_tasks_pending(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp); project,dag,ref=fixture(root)
            s=gate.asset_status(project,root,dag=dag)
            self.assertEqual([t['status'] for t in s['tasks']],['approved','pending'])
            self.assertEqual(s['tasks'][1]['dependency_pins']['a'*64]['sha256'],ref['sha256'])
            with patch('ai_studio.core.asset_tasks.gate.plan_asset_dag',return_value=dag):
                plan={'refs':[{'path':'hero.png','sha256':ref['sha256'],'asset_id':'hero','kind':'character'}]}
                self.assertEqual(gate.shot_gate(project,project['shots'][0],root,plan)['status'],'ready')
                self.assertEqual(gate.shot_gate(project,project['shots'][1],root,{'refs':[]})['status'],'blocked')
                self.assertEqual(gate.shot_gate(project,project['shots'][0],root,{'refs':[]})['status'],'blocked')

    def test_pin_revocation_and_hash_drift_block_dependents(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp); project,dag,ref=fixture(root)
            ref['approved']=False
            self.assertEqual([t['status'] for t in gate.asset_status(project,root,dag=dag)['tasks']],['pending','blocked'])
            ref['approved']=True; (root/'hero.png').write_bytes(b'changed')
            self.assertNotEqual(gate.asset_status(project,root,dag=dag)['tasks'][0]['status'],'approved')

    def test_claimed_generated_provenance_cannot_be_treated_as_import(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp); project,dag,ref=fixture(root); ref['asset_task']={'task_id':'a'*64,'fingerprint':'0'*64}
            with patch('ai_studio.core.asset_tasks.gate._verify_generated',side_effect=ValueError('stale provenance')):
                self.assertEqual(gate.asset_status(project,root,dag=dag)['tasks'][0]['status'],'stale')

    def test_imported_derived_asset_freezes_dependency_pins(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp); project,dag,ref=fixture(root)
            Image.new('RGB',(32,32),'#4672a8').save(root/'book.png')
            book={'path':'book.png','sha256':hashlib.sha256((root/'book.png').read_bytes()).hexdigest(),'approved':True}
            project['visual_assets']['props']={'book':{'references':[book]}}
            self.assertEqual(gate.asset_status(project,root,dag=dag)['tasks'][1]['status'],'stale')
            book['asset_dependencies']={'a'*64:{'path':'hero.png','sha256':ref['sha256']}}
            self.assertEqual(gate.asset_status(project,root,dag=dag)['tasks'][1]['status'],'approved')
            Image.new('RGB',(32,32),'#aabbcc').save(root/'hero.png')
            ref['sha256']=hashlib.sha256((root/'hero.png').read_bytes()).hexdigest()
            self.assertEqual(gate.asset_status(project,root,dag=dag)['tasks'][1]['status'],'stale')
