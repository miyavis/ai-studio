import unittest

from ai_studio.core.director import drama
from ai_studio.core.production import pipeline
from ai_studio.core.production.lip_sync_qc.mandarin import compare_closures


class DramaTests(unittest.TestCase):
    def actor(self, sid, group="desk", identity="long hair", coat="blue", ref="a", **data):
        return {"shot_id": sid, "assets": {"refs": [{"kind": "character", "asset_id": "lin",
                "view": "front", "sha256": ref*64}]}, "status": "ready", "blocked_reasons": [],
                "shot": {"cast": ["lin"], "production": {"drama": {
                    "group": group, "looks": {"lin": {"identity": identity, "wardrobe": coat}},
                    "beats": [{"actor": "lin", "action": "draws breath", "expression": "slight frown",
                               "gaze": "down"}], **data}}}}

    def check(self, *rows):
        plan = {"status": "ready", "shots": list(rows)}
        drama.attach(plan)
        return plan

    def test_intercut_keeps_wardrobe_and_pose(self):
        plan = self.check(self.actor(1, exit={"hand": "closed"}), self.actor(2, group="street", coat="tan"),
                          self.actor(3, entry={"hand": "open"}, coat="red"))
        self.assertEqual("blocked", plan["status"])
        self.assertEqual([1, 1], [f["previous_shot_id"] for f in plan["drama_review"]["findings"]])

    def test_outfit_change_does_not_waive_identity(self):
        plan = self.check(self.actor(1), self.actor(2, identity="short hair", coat="red",
                          changes={"wardrobe.lin": "changed before work"}))
        self.assertEqual(plan["status"], "blocked")
        self.assertIn("identity.lin", plan["shots"][1]["blocked_reasons"][0])

    def test_pin_change_requires_matching_reason(self):
        plan = self.check(self.actor(1), self.actor(2, ref="b"))
        self.assertEqual(plan["status"], "blocked")
        approved = self.check(self.actor(1), self.actor(2, ref="b", changes={"ref.lin.identity.front": "retouch"}))
        self.assertEqual(approved["status"], "ready")
        self.assertFalse(approved["drama_review"]["identity_verified"])

    def test_bad_beats_and_legacy(self):
        bad = self.actor(2, beats=[{"actor": "extra", "action": "smiles"}])
        self.assertEqual(self.check(bad)["status"], "blocked")
        self.assertNotIn("drama_review", self.check({"shot": {}}))
        self.assertEqual(drama.motion_prompt({}, "plain"), "plain")

    def test_prompt_scopes(self):
        shot = self.actor(1, entry={"lamp": "lit"}, exit={"lamp": "dark"})["shot"]
        shot["production"]["dialogue"] = {"mode": "dialogue", "speaker": "lin"}
        self.assertIn("lamp: lit", drama.direction(shot))
        self.assertNotIn("draws breath", drama.direction(shot))
        self.assertIn("Only lin speaks", drama.motion_prompt(shot, "Room."))
        self.assertIn("slight frown", drama.motion_prompt(shot, "Room."))
        self.assertIn("lamp: dark", drama.motion_prompt(shot, "Room."))

    def test_mandarin_bilabial_drift_and_missing(self):
        scope = {"speaker": "林", "audio": {"duration_seconds": 3}, "windows": [[.2, 1], [1.5, 2.8]]}
        marks = {"approved": True, "lip_scope_id": pipeline._sha(pipeline._bytes(scope)), "events": [
            {"index": 0, "initial": "b", "audio_time": .5, "closed_frame": 12},
            {"index": 1, "initial": "p", "audio_time": .8, "closed_frame": 25},
            {"index": 2, "initial": "m", "audio_time": 2, "closed_frame": None}]}
        measured = compare_closures(marks, scope, "别怕妈", 24)
        self.assertEqual([None,"check_closure_timing","missing_closure"], [m["flag"] for m in measured["events"]])
        self.assertRaises(ValueError, compare_closures, marks, dict(scope, speaker="妹"), "别怕妈", 24)
        marks["events"][1]["audio_time"] = 1.2
        self.assertRaises(ValueError, compare_closures, marks, scope, "别怕妈", 24)
