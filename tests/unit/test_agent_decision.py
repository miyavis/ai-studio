"""Finite local Agent delegation, exact observation evidence, and backward-safe history."""
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch

from ai_studio.core.asset_tasks.ledger import storage
from ai_studio.core.project import decision as d
from ai_studio.core.music.config import ROUTES


def spec(kind="mv", actions=None, *, expires_at=None):
    route_id, route = next(iter(ROUTES.items()))
    return {
        "request_id": "synthetic-test-owner-request", "kind": kind,
        "actions": actions or ["approve_plan", "select_stills", "select_final", "approve_asset"],
        "limits": {"max_jobs": 20, "max_steps": 100, "max_attempts_per_shot": 2,
                   "max_attempts_per_asset": 2, "max_attempts_per_voice": 2},
        "expires_at": expires_at if expires_at is not None else int(time.time()) + 3600,
        "rights": {"original_music": True, "authorized_audio": False, "voice_authorized": True,
                   "music_routes": [{"route_id": route_id, "license_url": route.license_url}],
                   "voice_routes": ["design"]},
        "output": {"destination": "output/master.mp4", "postprocess": None},
    }


class DecisionTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.project = self.root / "project.json"
        self.project.write_bytes(b'{"title":"synthetic QA"}')
        self.rev = storage.sha(self.project.read_bytes())
        self.state = "a" * 64
        self.file = self.root / "sheet.txt"
        self.file.write_bytes(b"synthetic evidence A")
        self.evidence = {"path": self.file.name, "sha256": storage.sha(self.file.read_bytes())}
        self.binding = {"plan_id": "b" * 64, "sha256": self.evidence["sha256"],
                        "candidate_id": "c" * 32}
        self.observation = {"method": "image_view", "notes": "Synthetic review fixture.",
                            "evidence": [self.evidence]}

    def auth(self, **args):
        return d.create_run_authorization(self.root, spec(**args), expected_revision=self.rev)

    def decide(self, auth, **args):
        opts = {"project_revision": self.rev, "state_revision": self.state,
                "observation": self.observation}
        return d.record_decision(self.root, auth["run_id"], "approve_asset", self.binding,
                                 **(opts | args))

    def verify(self, ref, **args):
        return d.verify_decision(self.root, ref, action="approve_asset", binding=self.binding, **args)

    def test_require_explicit_current_project_and_known_actions(self):
        with self.assertRaises(ValueError):
            d.create_run_authorization(self.root, spec(), expected_revision="0"*64)
        with self.assertRaises(ValueError):
            d.create_run_authorization(self.root, spec(actions=["shell.exec"]), expected_revision=self.rev)
        self.assertFalse((self.root / d.BASE).exists())
        with self.assertRaises((OSError, ValueError)):
            d.require_action(self.root, "0"*32, "approve_asset", self.binding)
        grant = self.auth()
        self.assertEqual(d.read_authorization(self.root, grant["run_id"], active=True), grant)
        with self.assertRaisesRegex(ValueError, "范围"):
            d.require_action(self.root, grant["run_id"], "render_music", {"route_id": "anything"})

    def test_scoped_routes_rights_video_and_postprocess(self):
        grant = self.auth(actions=["render_music", "prepare_voice", "import_music",
                                   "select_final", "postprocess"])
        rid = grant["spec"]["rights"]["music_routes"][0]["route_id"]
        d.require_action(self.root, grant["run_id"], "render_music", {"route_id": rid})
        for op, binding in (("render_music", {"route_id": "other"}),
                            ("prepare_voice", {"voice_route": "design"}),
                            ("import_music", {"path": "external.wav"}),
                            ("select_final", {"destination":"output/other.mp4"}),
                            ("postprocess", {"destination": "output/derivative.mp4"})):
            with self.subTest(op=op), self.assertRaises(ValueError):
                d.require_action(self.root, grant["run_id"], op, binding)
        d.require_action(self.root, grant["run_id"], "select_final", {"destination":"output/master.mp4"})
        comic = self.auth(kind="comic", actions=["prepare_voice"])
        d.require_action(self.root, comic["run_id"], "prepare_voice", {"voice_route":"design"})
        with self.assertRaises(ValueError):
            d.require_action(self.root, comic["run_id"], "prepare_voice", {"voice_route":"custom"})

    def test_bounded_steps_leave_room_for_two_ledger_events_per_step(self):
        value = spec()
        value["limits"]["max_steps"] = 9000
        grant = d.create_run_authorization(self.root, value, expected_revision=self.rev)
        self.assertEqual(grant["spec"]["limits"]["max_steps"], 9000)
        for bad in (9001, 20000, 32768, True):
            with self.subTest(max_steps=bad), self.assertRaisesRegex(ValueError, "预算"):
                value["limits"]["max_steps"] = bad
                d.create_run_authorization(self.root, value, expected_revision=self.rev)

    def test_actual_observation_and_wrong_current_revision_fail_closed(self):
        auth = self.auth()
        ref = self.decide(auth)
        self.assertEqual(set(ref), {"run_id","decision_id"})
        rec = self.verify(ref, for_apply=True)
        self.assertEqual(rec["actor"],"delegated_agent")
        self.file.write_bytes(b"evidence changed")
        with self.assertRaisesRegex(ValueError,"实际观察"):
            self.verify(ref, for_apply=True)
        with self.assertRaisesRegex(ValueError,"实际观察"):
            self.decide(auth)
        # Historical receipt verifies recorded provenance, not the current file.
        self.assertEqual(self.verify(ref),rec)
        self.file.write_bytes(b"synthetic evidence A")
        self.project.write_bytes(b'{"title":"different"}')
        with self.assertRaisesRegex(ValueError,"工程已变化"):
            self.verify(ref,for_apply=True)

    def test_wrong_action_binding_rejected_tampered_ref_rejected(self):
        auth = self.auth()
        ref = self.decide(auth)
        with self.assertRaises(ValueError):
            d.verify_decision(self.root,ref,action="approve_asset",
                              binding=self.binding|{"sha256":"0"*64})
        with self.assertRaises(ValueError):
            d.verify_decision(self.root,ref,action="approve_plan",binding=self.binding)
        path=self.root/d.BASE/ref["run_id"]/f'decisions/{ref["decision_id"]}.json'
        row=storage.document(self.root,path.relative_to(self.root).as_posix())
        path.write_bytes(storage.encoded(row|{"conclusion":"retry"}))
        with self.assertRaisesRegex(ValueError,"不匹配"):
            self.verify(ref)

    def test_revoke_blocks_new_decisions_and_applies_but_keeps_history(self):
        auth = self.auth()
        ref = self.decide(auth)
        revoked = d.revoke(self.root, auth["run_id"], reason="synthetic end")
        self.assertEqual(d.revoke(self.root,auth["run_id"],reason="second"),revoked)
        with self.assertRaisesRegex(ValueError,"已撤销"):
            self.decide(auth)
        with self.assertRaisesRegex(ValueError,"已撤销"):
            self.verify(ref,for_apply=True)
        self.assertEqual(self.verify(ref)["conclusion"],"approve")

    def test_expiry_blocks_apply_but_preserves_commit_validation(self):
        auth=self.auth(expires_at=int(time.time())+10)
        ref=self.decide(auth)
        future=(auth["spec"]["expires_at"]+1)*10**9
        with patch.object(d.time,"time_ns",return_value=future):
            with self.assertRaisesRegex(ValueError,"已过期"):
                self.verify(ref,for_apply=True)
            self.assertEqual(self.verify(ref)["conclusion"],"approve")

    def test_synthetic_actor_cannot_fake_preview_or_approve_rejected(self):
        auth=self.auth()
        wrong=self.observation|{"method":"technical_check"}
        with self.assertRaisesRegex(ValueError,"实际查看"):
            self.decide(auth,observation=wrong)
        wrong=self.observation|{"evidence":[{"path":"../outside","sha256":self.evidence["sha256"]}]}
        with self.assertRaises(ValueError):
            self.decide(auth,observation=wrong)
        rejected=self.decide(auth,conclusion="reject")
        with self.assertRaises(ValueError):
            self.verify(rejected,for_apply=True)
        self.assertEqual(self.verify(rejected,conclusion="reject")["conclusion"],"reject")

    def test_tampered_authorization_and_hardlinked_evidence_fail(self):
        auth=self.auth()
        ref=self.decide(auth)
        path=self.root/d.BASE/auth["run_id"]/"authorization.json"
        changed=auth|{"spec": auth["spec"]|{"request_id":"edited"}}
        path.write_bytes(storage.encoded(changed))
        with self.assertRaises(ValueError):
            self.verify(ref)
        second=self.auth()
        from os import link
        try:
            link(self.file,self.root/"hardlink.txt")
        except OSError as exc:
            self.skipTest(str(exc))
        with self.assertRaises(ValueError):
            self.decide(second)
