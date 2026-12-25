"""Asset work records are not a second approved asset registry."""
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
import io
from pathlib import Path
import os
import subprocess
import sys
import tempfile
import unittest

from PIL import Image

from ai_studio.core.asset_tasks import ledger


class AssetLedgerTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.task = {"task_id": "1"*64, "fingerprint": "2"*64, "kind": "character",
                     "asset_id": "courier", "variant": {"view": "front"}, "required_by":[1],
                     "dependencies": []}
        self.route = "3"*64
        self.artifact = self.image("fixture.png")

    def image(self, rel, color="red"):
        b = io.BytesIO()
        Image.new("RGB", (8, 8), color).save(b, "PNG")
        path = self.root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b.getvalue())
        return {"path": rel, "sha256": sha256(b.getvalue()).hexdigest()}

    def reserve(self, **options):
        pins = options.pop("dependency_pins", {})
        return ledger.reserve_attempt(self.root,self.task,route_id=self.route,dependency_pins=pins,**options)

    def render(self, pins=None):
        pins = pins or {}
        with self.reserve(dependency_pins=pins) as a:
            return ledger.finish_attempt(self.root,self.task,a["attempt_id"],artifact=self.artifact)

    def test_read_only_and_interruption_then_failure(self):
        self.assertEqual(ledger.read_task(self.root,self.task)["status"], "pending")
        self.assertFalse((self.root/"output").exists())
        with self.reserve() as active:
            self.assertEqual(ledger.read_task(self.root,self.task)["status"], "rendering")
            def second():
                with self.reserve():
                    pass
            with ThreadPoolExecutor(1) as pool:
                with self.assertRaisesRegex(ValueError, "busy"):
                    pool.submit(second).result(timeout=10)
        self.assertEqual(ledger.read_task(self.root,self.task)["status"], "interrupted")
        with self.reserve() as act:
            self.assertNotEqual(active["attempt_id"],act["attempt_id"])
            ledger.finish_attempt(self.root,self.task,act["attempt_id"],error="offline")
        self.assertEqual(ledger.read_task(self.root,self.task)["status"], "failed")
        with self.assertRaisesRegex(ValueError,"budget"):
            with self.reserve(max_attempts=2):
                pass

    def test_review_approve_promote_immutable(self):
        c = self.render()
        aid = c["attempt_id"]
        with self.assertRaises(ValueError):
            ledger.approve_candidate(self.root,self.task,aid,"4"*64,dependency_pins={})
        review = ledger.review_candidate(self.root,self.task,aid,dependency_pins={})
        html = (self.root/review["review_path"]).read_text("utf-8")
        self.assertIn("data:image/png;base64,",html)
        self.assertIn(c["candidate"]["sha256"],html)
        app = review["approval_id"]
        with self.assertRaises(ValueError):
            ledger.promote_candidate(self.root,self.task,aid,app,dependency_pins={})
        ledger.approve_candidate(self.root,self.task,aid,app,dependency_pins={})
        self.assertEqual(ledger.read_task(self.root,self.task)["status"],"approved")
        promoted = ledger.promote_candidate(self.root,self.task,aid,app,dependency_pins={})
        entry = promoted["registry_entry"]
        self.assertEqual(entry["collection"],"characters")
        self.assertEqual(entry["asset_id"],"courier")
        ref=entry["reference"]
        self.assertIs(ref["approved"],True)
        self.assertEqual(ref["view"],"front")
        self.assertEqual(ref["path"],c["candidate"]["path"])
        self.assertEqual(ref["asset_task"]["approval_id"],app)
        self.assertTrue(ledger.verify_promoted(self.root,self.task,ref,dependency_pins={}))
        self.assertFalse((self.root/"project.json").exists())
        self.assertEqual(ledger.read_task(self.root,self.task)["status"],"promoted")
        self.assertEqual(ledger.promote_candidate(self.root,self.task,aid,app,dependency_pins={}),promoted)
        stale = dict(self.task,fingerprint="5"*64)
        with self.assertRaises(ValueError):
            ledger.verify_promoted(self.root,stale,ref,dependency_pins={})
        self.assertEqual(ledger.read_task(self.root,stale)["status"],"stale")

    def test_immutable_review_and_dependency_pin(self):
        self.task["dependencies"]=["6"*64]
        pins={"6"*64:self.image("dependency.png")}
        c=self.render(pins)
        aid=c["attempt_id"]
        with self.assertRaisesRegex(ValueError,"dependency"):
            ledger.review_candidate(self.root,self.task,aid,dependency_pins={})
        review=ledger.review_candidate(self.root,self.task,aid,dependency_pins=pins)
        self.image("dependency.png","blue")
        with self.assertRaises(ValueError):
            ledger.approve_candidate(self.root,self.task,aid,review["approval_id"],dependency_pins=pins)
        self.image("dependency.png")
        (self.root/review["review_path"]).write_text("<p>tampered</p>", "utf-8")
        with self.assertRaises(ValueError):
            ledger.approve_candidate(self.root,self.task,aid,review["approval_id"],dependency_pins=pins)

    def test_immutable_attempt_bad_image_and_revocation(self):
        invalid=self.root/"invalid.png"
        invalid.write_bytes(b"not png")
        with self.reserve() as att:
            aid=att["attempt_id"]
            with self.assertRaises(ValueError):
                ledger.finish_attempt(self.root,self.task,aid,artifact={"path":"invalid.png","sha256":sha256(invalid.read_bytes()).hexdigest()})
            c=ledger.finish_attempt(self.root,self.task,aid,artifact=self.artifact)
            self.assertEqual(c,ledger.finish_attempt(self.root,self.task,aid,artifact=self.artifact))
            with self.assertRaises(ValueError):
                ledger.finish_attempt(self.root,self.task,aid,error="changed")
        review=ledger.review_candidate(self.root,self.task,aid,dependency_pins={})
        with self.assertRaisesRegex(ValueError,"revoked"):
            ledger.approve_candidate(self.root,self.task,aid,review["approval_id"],dependency_pins={},validate_current=lambda: False)
        self.assertEqual(ledger.read_task(self.root,self.task)["status"],"needs_review")

    def test_reject_external_candidate_path(self):
        with self.reserve() as att:
            with self.assertRaises(ValueError):
                ledger.finish_attempt(self.root,self.task,att["attempt_id"],artifact=dict(self.artifact,path="../outside.png"))


    def test_dead_process_releases_lock_and_orphan_start_does_not_consume_budget(self):
        # The child exits while actually owning the OS lock, bypassing finally.
        program = """
import os, sys
from ai_studio.core.asset_tasks import ledger
task = {"task_id":"1"*64,"fingerprint":"2"*64,"kind":"character",
        "asset_id":"courier","variant":{"view":"front"},"dependencies":[]}
with ledger.reserve_attempt(sys.argv[1],task,route_id="3"*64,dependency_pins={}):
    os._exit(0)
"""
        proc = subprocess.run([sys.executable,"-B","-c",program,str(self.root)],
                              capture_output=True,text=True,timeout=10)
        self.assertEqual(proc.returncode,0,proc.stderr)
        row = ledger.read_task(self.root,self.task,dependency_pins={})
        self.assertEqual((row["status"],row["attempt_count"]),("interrupted",1))
        orphan = (self.root/"output"/"asset_tasks"/self.task["task_id"]/
                  self.task["fingerprint"]/"attempts"/("4"*32))
        orphan.mkdir()
        (orphan/".asset-incomplete").write_bytes(b"partial")
        with self.reserve(max_attempts=2) as attempt:
            self.assertNotEqual(attempt["attempt_id"],row["attempts"][0]["attempt_id"])
            ledger.finish_attempt(self.root,self.task,attempt["attempt_id"],error="new attempt stopped")
        self.assertEqual(ledger.read_task(self.root,self.task)["attempt_count"],2)
        (orphan/"result.json").write_text("{}")
        with self.assertRaisesRegex(ValueError,"without a start"):
            ledger.read_task(self.root,self.task)

    def test_removed_or_changed_promoted_inputs_fail_closed(self):
        self.task["dependencies"]=["6"*64]
        p1={ "6"*64:self.image("dependency.png") }
        c=self.render(p1)
        aid=c["attempt_id"]
        review=ledger.review_candidate(self.root,self.task,aid,dependency_pins=p1)
        approval=review["approval_id"]
        with self.assertRaisesRegex(ValueError,"approval_id"):
            ledger.approve_candidate(self.root,self.task,aid,None,dependency_pins=p1)
        ledger.approve_candidate(self.root,self.task,aid,approval,dependency_pins=p1)
        promoted=ledger.promote_candidate(self.root,self.task,aid,approval,dependency_pins=p1)
        ref=promoted["registry_entry"]["reference"]
        with self.assertRaises(ValueError):
            ledger.verify_promoted(self.root,self.task,dict(ref,approved=1),dependency_pins=p1)
        p2={"6"*64:self.image("dependency.png","blue")}
        with self.assertRaisesRegex(ValueError,"dependency"):
            ledger.verify_promoted(self.root,self.task,ref,dependency_pins=p2)
        row=ledger.read_task(self.root,self.task,dependency_pins=p2)
        self.assertEqual(row["status"],"stale")
        self.image("dependency.png")
        self.assertTrue(ledger.verify_promoted(self.root,self.task,ref,dependency_pins=p1))
        (self.root/ref["path"]).unlink()
        with self.assertRaises((ValueError,OSError)):
            ledger.verify_promoted(self.root,self.task,ref,dependency_pins=p1)

    def test_approval_callback_modifying_exact_candidate_does_not_approve(self):
        c=self.render()
        aid=c["attempt_id"]
        review=ledger.review_candidate(self.root,self.task,aid,dependency_pins={})
        def revoked_at_boundary():
            (self.root/c["candidate"]["path"]).write_bytes(b"tampered")
            return True
        with self.assertRaisesRegex(ValueError,"changed before"):
            ledger.approve_candidate(self.root,self.task,aid,review["approval_id"],dependency_pins={},
                                     validate_current=revoked_at_boundary)
        self.assertFalse((self.root/review["review_path"]).with_name("approved.json").exists())

    def test_in_project_symlink_candidates_are_not_trusted(self):
        alias=self.root/"alias.png"
        try:
            alias.symlink_to(self.root/"fixture.png")
        except OSError as exc:
            self.skipTest(f"system does not permit symlink fixtures: {exc}")
        with self.reserve() as att:
            with self.assertRaisesRegex(ValueError,"symlink or reparse"):
                ledger.finish_attempt(self.root,self.task,att["attempt_id"],
                                      artifact=dict(self.artifact,path="alias.png"))


if __name__=="__main__":
    unittest.main()
