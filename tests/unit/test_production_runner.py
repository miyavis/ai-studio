"""Durability and budget checks against real authorization storage, fake operations."""
import json
import tempfile
import time
import unittest
from unittest.mock import patch
from pathlib import Path

from ai_studio.core.asset_tasks.ledger import storage
from ai_studio.core.project import decision
from ai_studio.core.production.runner import engine, ledger

def authorize(root,kind="comic",actions=None,rights=None,**caps):
    return decision.create_run_authorization(root,{
        "request_id":"synthetic regression user grant","kind":kind,"actions":actions or ["render_shot","recover_shot"],
        "limits":{"max_jobs":5,"max_steps":15,"max_attempts_per_shot":2,"max_attempts_per_asset":2,
                  "max_attempts_per_voice":2,**caps},
        "expires_at":int(time.time())+120,"rights":{"original_music":False,"authorized_audio":True,
        "voice_authorized":False,"music_routes":[],"voice_routes":[],**(rights or {})},
        "output":{"destination":"output/test.mp4","postprocess":None}},
        expected_revision=storage.sha((root/"project.json").read_bytes()))["run_id"]

class Fake:
    def __init__(self):
        self.executed=[]
        self.plan="a"*64
        self.next="render_shot"
        self.crash=False
        self.proof=None

    def observe(self,root,spec,rows,choice):
        if self.next is None:
            return None,{"status":"completed"}
        return engine.Step(self.next,{"shot_id":1,"plan_id":self.plan},"shot:1"),{"status":"ready"}

    def execute(self,root,step,ref,deadline,guard=None):
        self.executed.append(step)
        if self.crash:
            raise OSError("simulated lost response")
        return {"status":"submitted" if step.action=="render_shot" else "rendered","plan_id":self.plan}

    def reconcile(self,root,reservation):
        return self.proof

class RunnerTests(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root=Path(temp.name)
        (self.root/"project.json").write_text(json.dumps({"shots":[]}))

    def test_budget_keeps_charges_across_plan_changes(self):
        rid=authorize(self.root)
        adapter=Fake()
        self.assertEqual(engine.run(self.root,rid,adapter=adapter)["status"],"waiting")
        adapter.plan="b"*64
        self.assertEqual(engine.run(self.root,rid,adapter=adapter)["status"],"waiting")
        adapter.plan="c"*64
        out=engine.run(self.root,rid,adapter=adapter)
        self.assertEqual(out["status"],"paused")
        self.assertEqual(len(adapter.executed),2)
        self.assertEqual(out["jobs_reserved"],2)

    def test_failed_process_cannot_resubmit_without_original_proof(self):
        rid=authorize(self.root)
        adapter=Fake();adapter.crash=True
        a=engine.run(self.root,rid,adapter=adapter)
        self.assertEqual(a["status"],"interrupted")
        self.assertEqual(engine.run(self.root,rid,adapter=adapter)["status"],"interrupted")
        self.assertEqual(len(adapter.executed),1)
        adapter.crash=False;adapter.proof={"status":"submitted","job_id":"original"}
        adapter.next="recover_shot"
        result=engine.run(self.root,rid,adapter=adapter,steps=1)
        self.assertEqual(result["status"],"paused")
        self.assertEqual(result["jobs_reserved"],1)
        self.assertEqual([x.action for x in adapter.executed],["render_shot","recover_shot"])

    def test_scope_revocation_and_unrelated_revision(self):
        rid=authorize(self.root,actions=["recover_shot"])
        fake=Fake()
        self.assertEqual(engine.run(self.root,rid,adapter=fake)["status"],"blocked")
        self.assertFalse(fake.executed)
        (self.root/"project.json").write_text('{"shots":[],"changed":true}')
        self.assertEqual(engine.run(self.root,rid,adapter=fake)["status"],"blocked")
        decision.revoke(self.root,rid,reason="cancelled")
        with self.assertRaises(ValueError):
            engine.run(self.root,rid,adapter=fake)
        self.assertEqual(engine.status(self.root,rid,adapter=fake)["status"],"revoked")

    def test_status_is_read_only_and_unknown_action_rejected(self):
        rid=authorize(self.root)
        fake=Fake()
        self.assertEqual(engine.status(self.root,rid,adapter=fake)["status"],"ready")
        self.assertEqual(ledger.events(self.root,rid),[])
        with self.assertRaises(ValueError):
            engine.Step("shell",{"argv":["echo","bad"]})
        with self.assertRaises(ValueError):
            engine.run(self.root,rid,adapter=fake,choice={"action":"shell","argv":[]})
        self.assertFalse(fake.executed)

    def test_external_edit_between_effects_cannot_become_authorized(self):
        rid=authorize(self.root,actions=["recover_shot"])
        fake=Fake(); fake.next="recover_shot"
        append=ledger.append
        def modify(root,run_id,rows,data):
            append(root,run_id,rows,data)
            if data["kind"]=="result":
                (root/"project.json").write_text('{"shots":[],"outside":"changed"}')
        with patch.object(ledger,"append",side_effect=modify):
            result=engine.run(self.root,rid,adapter=fake)
        self.assertEqual(result["status"],"blocked")
        self.assertEqual(len(fake.executed),1)

    def test_observation_rejects_nested_project_in_shared_parent(self):
        from ai_studio.core.production.runner.observation import state_revision
        folder = self.root/"output/production/reviews/test"
        folder.mkdir(parents=True)
        (folder/"approval.json").write_text("{}", encoding="utf-8")
        state_revision(self.root)
        (folder.parent/"project.json").write_text("{}", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "nested project"):
            state_revision(self.root)

    def test_observation_excludes_runner_ledger_but_binds_native_and_authored_evidence(self):
        from ai_studio.core.production.runner.observation import state_revision
        (self.root/"project.json").write_text('{"shots":[{"production":{"dialogue":{"audio":{"path":"voice.wav"}}}}]}')
        (self.root/"voice.wav").write_bytes(b"test audio")
        before=state_revision(self.root)
        rid=authorize(self.root)
        self.assertEqual(before,state_revision(self.root))
        with storage.claim(self.root,ledger.BASE+"/claim",create=True) as active:
            self.assertTrue(active)
            self.assertEqual(before,state_revision(self.root))
        evidence=self.root/"output/production/reviews/fake"
        evidence.mkdir(parents=True)
        (evidence/"approval.json").write_text("{}")
        after=state_revision(self.root)
        self.assertNotEqual(after,before)
        (evidence/"approval.json").write_text('{"modified":true}')
        after2=state_revision(self.root)
        self.assertNotEqual(after,after2)
        (self.root/"voice.wav").write_bytes(b"other audio")
        self.assertNotEqual(after2,state_revision(self.root))
