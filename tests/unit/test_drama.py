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

    def test_same_beat_reaction_and_local_time(self):
        beat = {"actor": "lin", "action": "lowers hand", "marker": "chorus",
                "also": {"mei": "glances down"}}
        row = self.actor(1, beats=[beat])
        shot = row["shot"]
        shot["cast"].append("mei")
        shot["production"]["drama"]["looks"]["mei"] = {"identity": "bob", "wardrobe": "red"}
        shot["production"]["dialogue"] = {"mode": "dialogue", "speaker": "lin"}
        timing = {"fps": 24, "frames": 96, "markers": [{"label": "chorus", "frame": 132, "offset_frame": 36}]}
        row["route"] = {"timing": timing}
        self.assertEqual("ready", self.check(row)["status"])
        self.assertNotIn("glances", drama.direction(shot))
        motion = drama.motion_prompt(shot, "Hold.", timing=timing)
        self.assertIn("Early in the shot, lin: lowers hand. At the same time, mei: glances down.", motion)
        self.assertNotIn("1.5", motion)
        self.assertIn("Only lin speaks", motion)
        self.assertNotIn("chorus", motion)
        for actor in ("lin", "extra"):
            beat["also"] = {actor: "blinks"}
            self.assertRaises(ValueError, drama.parse, shot)

    def test_short_cut_motion_respects_retained_range_and_endpoints(self):
        shot = self.actor(1, beats=[{"actor": "lin", "action": "turns", "marker": "turn"}])["shot"]
        timing = {"fps": 24, "frames": 36, "markers": [{"label": "turn", "offset_frame": 32}]}
        prefix = drama.motion_prompt(shot, "Room.", timing=timing)
        self.assertIn("opening third", prefix)
        self.assertIn("Early in the shot", prefix)
        full = drama.motion_prompt(shot, "Room.", timing=timing, endpoints=True)
        self.assertIn("first frame to the last", full)
        self.assertIn("As the shot ends", full)
        self.assertEqual(timing["frames"], 36)

    def test_marker_must_be_unique_in_range_and_ordered(self):
        for offsets in ([], [96], [-1], [36, 36], [48, 24], [12, 12]):
            with self.subTest(offsets=offsets):
                markers = [{"label": str(i), "offset_frame": v} for i, v in enumerate(offsets)]
                beats = [{"actor": "lin", "action": "turns", "marker": str(i)}
                         for i in range(max(1, len(markers)))]
                if offsets == [36, 36]:
                    markers[1]["label"] = "0"
                row = self.actor(1, beats=beats)
                row["route"] = {"timing": {"fps": 24, "frames": 96, "markers": markers}}
                self.assertEqual("blocked", self.check(row)["status"])

    def test_observation_survives_cutaway_without_inventing_unseen_details(self):
        rows = [self.actor(1, exit={"lamp": "on"}), self.actor(2, group="street"),
                self.actor(3, entry={"hand": "open"})]
        self.assertRaises(ValueError, drama.handoff, rows, 1, {})
        self.assertRaises(ValueError, drama.handoff, rows, 1, {"lamp": "off"})
        self.assertRaises(ValueError, drama.handoff, rows, 1, {"hand": "closed"})
        rows[2]["shot"]["production"]["drama"]["changes"] = {"state.hand": "opens off camera"}
        result = drama.handoff(rows, 1, {"hand": "closed"})
        self.assertEqual(result, {"observed_exit": {"hand": "closed"}, "next_shot_id": 3,
                                  "next_entry": {"hand": "open"}})
        self.assertIsNone(drama.handoff(rows, 3, {"hand": "open"})["next_shot_id"])

    def test_observation_checks_next_declared_entry_across_empty_same_group(self):
        rows = [self.actor(1), self.actor(2), self.actor(3, entry={"lamp": "off"})]
        with self.assertRaisesRegex(ValueError, r"3.*off"):
            drama.handoff(rows, 1, {"lamp": "on"})

        rows[2]["shot"]["production"]["drama"]["entry"]["lamp"] = "on"
        self.assertEqual(drama.handoff(rows, 1, {"lamp": "on"}), {
            "observed_exit": {"lamp": "on"}, "next_shot_id": 2, "next_entry": {}})

    def test_observation_tracks_each_field_until_next_declaration(self):
        rows = [self.actor(1), self.actor(2, entry={"lamp": "on"}),
                self.actor(3, group="street", entry={"door": "open"}),
                self.actor(4, entry={"door": "open"})]
        with self.assertRaisesRegex(ValueError, r"4.*open"):
            drama.handoff(rows, 1, {"lamp": "on", "door": "closed"})
        rows[3]["shot"]["production"]["drama"]["changes"] = {"state.door": "opens off camera"}
        self.assertEqual(drama.handoff(rows, 1, {"lamp": "on", "door": "closed"})["next_shot_id"], 2)

    def test_observation_does_not_cross_later_declared_transition_or_invent_facts(self):
        # An intervening authored exit may change the field. The original
        # observation cannot establish the later clip's actual exit.
        rows = [self.actor(1, exit={"door": "closed"}), self.actor(2, exit={"lamp": "off"}),
                self.actor(3, entry={"lamp": "off", "door": "open"})]
        result = drama.handoff(rows, 1, {"lamp": "on"})
        self.assertEqual(result["observed_exit"], {"lamp": "on"})
        # Another group's declared exit cannot consume the original group's fact.
        rows[1]["shot"]["production"]["drama"]["group"] = "street"
        with self.assertRaises(ValueError):
            drama.handoff(rows, 1, {"lamp": "on"})

    def test_unmatched_change_does_not_discard_observation(self):
        rows = [self.actor(1), self.actor(2, changes={"state.lamp": "unspecified change"}),
                self.actor(3, entry={"lamp": "off"})]
        with self.assertRaises(ValueError):
            drama.handoff(rows, 1, {"lamp": "on"})

    def test_wardrobe_only_does_not_count_as_identity(self):
        row = self.actor(1)
        row["assets"]["refs"][0]["reference_role"] = "wardrobe"
        self.assertEqual("manual_identity", drama.review([row])["findings"][0]["code"])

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
        measured = compare_closures(marks, scope, "别怕妈", 24, shot_frames=96)
        self.assertEqual([None,"check_closure_timing","missing_closure"], [m["flag"] for m in measured["events"]])
        self.assertRaises(ValueError, compare_closures, marks, dict(scope, speaker="妹"), "别怕妈", 24, shot_frames=96)
        marks["events"][1]["audio_time"] = 1.2
        self.assertRaises(ValueError, compare_closures, marks, scope, "别怕妈", 24, shot_frames=96)

    def test_closure_after_dialogue_but_inside_shot_remains_reviewable(self):
        scope = {"speaker": "林", "audio": {"duration_seconds": 2}, "windows": [[.2, 2]]}
        marks = {"approved": True, "lip_scope_id": pipeline._sha(pipeline._bytes(scope)), "events": [
            {"index": 0, "initial": "b", "audio_time": 1.9, "closed_frame": 51}]}
        row = compare_closures(marks, scope, "别", 24, shot_frames=96)["events"][0]
        self.assertEqual(row["flag"], "check_closure_timing")
        self.assertAlmostEqual(row["delta_seconds"], .225)
        marks["events"][0]["closed_frame"] = 96
        self.assertRaises(ValueError, compare_closures, marks, scope, "别", 24, shot_frames=96)
        marks["events"][0].update(closed_frame=51, audio_time=2.1)
        self.assertRaises(ValueError, compare_closures, marks, scope, "别", 24, shot_frames=96)


class EditorialCoverageTests(unittest.TestCase):
    def test_interior_gap_does_not_compare_nonadjacent_same_scene(self):
        from unittest.mock import patch
        from ai_studio.core.production import episode

        rows = [{"shot_id": sid, "shot": {}, "route": {"timing": {
            "fps": 24, "start_frame": (sid-1)*96, "end_frame": sid*96, "frames": 96}}}
                for sid in (1, 2, 3)]
        takes = [{"shot_id": sid, "attempt_id": str(sid), "artifact": {"path": f"{sid}.mp4"}}
                 for sid in (1, 3)]
        project = {"production": {"flow": {"scenes": [{"id": "room", "shot_ids": [1,2,3]}]}}}
        with patch.object(episode, "_selected", return_value=(None, project, {"shots": rows}, takes, 288, lambda: None)), \
             patch.object(episode, "inspect_video_continuity", return_value={"status": "needs_review", "findings": []}) as qc:
            report = episode.episode_qc(None, "a"*64, {"1":"1","3":"3"}, partial=True)
        self.assertEqual(report["coverage"]["pending_shot_ids"], [2])
        self.assertEqual([(r["start_frame"],r["end_frame"]) for r in report["scenes"]], [(0,96),(192,288)])
        self.assertEqual(qc.call_count, 2)
        self.assertTrue(all(call.kwargs["previous"] is None for call in qc.call_args_list))

    def test_current_visual_record_requires_independent_observation_and_guard(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from ai_studio.core.production import visual_review
        from ai_studio.core.asset_tasks.ledger import storage
        with TemporaryDirectory() as temp:
            root = Path(temp)
            plan = {"plan_id": "a"*64}
            row = {"shot_id": 1, "route": {"director_source":{"sha256":"b"*64},
                    "render_frames": 100, "timing": {"frames": 96}}}
            candidate={"attempt_id":"c"*32,"job_id":"job","artifact":{
                "path":"candidate.mp4","sha256":"d"*64,"kind":"video"}}
            record=visual_review._binding(plan,row,candidate)
            record.update(schema_version=2,visual_result="pass",dual_agent_visual=True,
                          visual_notes="primary real clip review",basis="declared-actual-video-observations")
            rel=visual_review._path(plan["plan_id"],1,candidate["attempt_id"])
            path=root/rel
            path.parent.mkdir(parents=True)
            path.write_bytes(storage.encoded(record))
            self.assertFalse(visual_review.visual_go(root,plan,row,candidate))
            record["independent_notes"]=record["visual_notes"]
            path.write_bytes(storage.encoded(record))
            self.assertFalse(visual_review.visual_go(root,plan,row,candidate))
            record["independent_notes"]="independent clip review"
            path.write_bytes(storage.encoded(record))
            proof=visual_review.visual_go_proof(root,plan,row,candidate)
            self.assertTrue(proof)
            visual_review.check_proofs(root,[proof])
            record["independent_notes"]="changed evidence"
            path.write_bytes(storage.encoded(record))
            with self.assertRaises(ValueError):
                visual_review.check_proofs(root,[proof])
            record["schema_version"]=99
            path.write_bytes(storage.encoded(record))
            self.assertFalse(visual_review.visual_go(root,plan,row,candidate))
            # The ordinary result may contain an untrusted adoption-shaped field.
            # Only the exact object returned by authenticated adopted_candidates
            # may bypass reading the existing approved original GO record.
            path.unlink()
            candidate["adoption"]={"adoption_id":"e"*64,"source_plan_id":"f"*64}
            self.assertFalse(visual_review.visual_go(root,plan,row,candidate))
            self.assertIsNotNone(visual_review.visual_go_proof(root,plan,row,candidate,verified_adoption=True))
