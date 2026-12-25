"""CLI checks for manual adjudication of exact lip-QC inputs, no media rendering."""
import contextlib
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from ai_studio.cli.production import main
from ai_studio.core.production import pipeline


class LipReviewBindingTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.pid, self.rid, self.aid = "a" * 64, "b" * 64, "c" * 32
        self.audio = {"path": "lines.wav", "sha256": "d" * 64, "approved": True,
                      "offset_seconds": 1.75, "duration_seconds": 2.5}
        self.dialogue = {"status": "ready", "binding_status": "advisory_only",
                         "mode": "dialogue", "speaker": "A", "audio": self.audio,
                         "mouth_visible": True,
                         "windows": [{"start_seconds": 0.2, "end_seconds": 1.75}]}
        self.row = {"shot_id": 1, "shot": {"shot_id": 1, "production": {"dialogue": {"mode": "dialogue"}}},
                    "route": {"route_id": self.rid, "media_type": "video"}, "dialogue": self.dialogue}
        self.plan = {"plan_id": self.pid, "status": "ready", "shots": [self.row]}
        self.candidate = {"attempt_id": self.aid, "shot_id": 1, "status": "rendered", "plan_id": self.pid,
                          "route_id": self.rid, "render_id": "0" * 32,
                          "artifact": {"path": "candidate.mkv", "sha256": "e" * 64, "kind": "video"}}
        self.mocks = {}
        for name, kwargs in (
            ("_context", {"return_value": (self.root, {}, self.plan)}),
            ("_review", {}), ("_receipts", {"return_value": [self.candidate]}),
            ("_artifact", {"return_value": self.root / "candidate.mkv"}),
        ):
            active = patch.object(pipeline, name, **kwargs)
            self.mocks[name] = active.start()
            self.addCleanup(active.stop)

    def invoke(self, command, *args):
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            rc = main([str(self.root), command, "1", self.aid, *map(str, args)])
        return rc, json.loads(output.getvalue())

    def test_qc_reports_current_audio_and_video_review_scope(self):
        with patch("ai_studio.core.production.lip_sync_qc.inspect_lip_sync",
                   return_value={"status": "needs_review"}) as inspect:
            rc, outcome = self.invoke("lip-qc")
            self.assertEqual(2, rc, outcome)
            self.assertEqual(outcome["lip_review_scope"]["audio"]["sha256"], self.audio["sha256"])
            self.assertEqual(outcome["lip_review_scope"]["video"]["sha256"], self.candidate["artifact"]["sha256"])
            self.assertEqual(outcome["lip_review_scope"]["windows"], [[0.2, 1.75]])
            self.assertEqual(outcome["lip_review_scope"]["binding_status"], "advisory_only")
            old = outcome["lip_review_id"]
            self.assertEqual(old, self.invoke("lip-qc")[1]["lip_review_id"])
            self.audio["offset_seconds"] = 2.75
            self.assertNotEqual(old, self.invoke("lip-qc")[1]["lip_review_id"])
            self.assertEqual(inspect.call_args.kwargs["window"]["audio_start"], 2.75)

    def test_identical_media_scope_different_measurement_or_roi_changes_review_id(self):
        roi = {"x": 0.25, "y": 0.25, "width": 0.25, "height": 0.25,
               "approved": True, "locked_framing": True, "video_sha256": "e" * 64}
        with patch("ai_studio.core.production.lip_sync_qc.inspect_lip_sync",
                   return_value={"status": "needs_review", "timing_proxy": {"lag_seconds": 0.2}}) as inspect:
            first = self.invoke("lip-qc", "--roi", json.dumps(roi))[1]
            inspect.return_value["timing_proxy"]["lag_seconds"] = 0.25
            changed_report = self.invoke("lip-qc", "--roi", json.dumps(roi))[1]
            roi["x"] = 0.3
            changed_roi = self.invoke("lip-qc", "--roi", json.dumps(roi))[1]
        self.assertEqual(first["lip_scope_id"], changed_report["lip_scope_id"])
        self.assertEqual(first["lip_scope_id"], changed_roi["lip_scope_id"])
        self.assertEqual(3, len({x["lip_review_id"] for x in (first, changed_report, changed_roi)}))
        self.assertEqual(changed_roi["lip_review_evidence"]["roi"]["x"], 0.3)

    def test_late_revocation_removes_measurement(self):
        def revoke(*_args, **_kwargs):
            self.mocks["_review"].side_effect = pipeline.Blocked("approval revoked during decode")
            return {"status": "needs_review", "timing_proxy": {"lag": 0.2}}
        with patch("ai_studio.core.production.lip_sync_qc.inspect_lip_sync", side_effect=revoke):
            rc, outcome = self.invoke("lip-qc")
        self.assertEqual(2, rc)
        self.assertEqual("blocked", outcome["status"])
        self.assertNotIn("timing_proxy", outcome)
        self.assertNotIn("lip_review_id", outcome)

    def test_late_in_place_candidate_mutation_removes_measurement(self):
        def change(*_args, **_kwargs):
            self.candidate["artifact"]["sha256"] = "f" * 64
            return {"status": "needs_review", "timing_proxy": {"lag": 0.2}}
        with patch("ai_studio.core.production.lip_sync_qc.inspect_lip_sync", side_effect=change):
            rc, outcome = self.invoke("lip-qc")
        self.assertEqual(2, rc)
        self.assertEqual("blocked", outcome["status"])
        self.assertNotIn("lip_review_id", outcome)

    def test_roi_has_to_be_bound_to_actual_candidate_hash(self):
        roi = {"x": 0.25, "y": 0.25, "width": 0.25, "height": 0.25, "approved": True, "locked_framing": True}
        with patch("ai_studio.core.production.lip_sync_qc.inspect_lip_sync", return_value={"status": "needs_review"}) as inspect:
            self.assertEqual("blocked", self.invoke("lip-qc", "--roi", json.dumps(roi))[1]["status"])
            roi["video_sha256"] = "7" * 64
            self.assertEqual("blocked", self.invoke("lip-qc", "--roi", json.dumps(roi))[1]["status"])
            inspect.assert_not_called()
            roi["video_sha256"] = self.candidate["artifact"]["sha256"]
            self.assertEqual("needs_review", self.invoke("lip-qc", "--roi", json.dumps(roi))[1]["status"])
            self.assertEqual(inspect.call_count, 1)
            self.assertNotIn("video_sha256", inspect.call_args.kwargs["roi"])

    def test_mouth_repair_requires_explicit_matching_manual_review_and_rechecks(self):
        params = ("--patch", json.dumps({"path": "patch.mkv", "sha256": "1" * 64, "approved": True}),
                  "--mask", json.dumps({"path": "roi.png", "sha256": "2" * 64, "approved": True}),
                  "--start-frame", 2, "--end-frame", 5)
        with patch("ai_studio.core.production.lip_sync_qc.inspect_lip_sync", return_value={"status": "needs_review"}) as inspect, \
             patch("ai_studio.core.production.mouth_repair.plan_mouth_repair", return_value={"status": "ready"}) as recipe, \
             patch("ai_studio.core.production.mouth_repair.apply_mouth_repair", return_value={"status": "ready"}) as apply:
            result = self.invoke("lip-qc")[1]
            review_id = result["lip_review_id"]
            evidence = json.dumps(result["lip_review_evidence"])
            self.assertEqual("blocked", self.invoke("mouth-repair-plan", *params)[1]["status"])
            self.assertEqual("blocked", self.invoke("mouth-repair-plan", *params,
                                                    "--lip-review-id", review_id)[1]["status"])
            self.assertEqual("blocked", self.invoke("mouth-repair-plan", *params,
                "--lip-review-id", "4" * 64, "--confirm-lip-defect")[1]["status"])
            self.assertEqual("blocked", self.invoke("mouth-repair-plan", *params,
                "--lip-review-id", review_id, "--confirm-lip-defect")[1]["status"])
            self.assertEqual("blocked", self.invoke("mouth-repair-plan", *params,
                "--lip-review-id", result["lip_scope_id"], "--lip-review-evidence", evidence,
                "--confirm-lip-defect")[1]["status"])
            recipe.assert_not_called()
            approved = (*params, "--lip-review-id", review_id, "--lip-review-evidence", evidence, "--confirm-lip-defect")
            forged = {**result["lip_review_evidence"], "report_sha256":"f"*64}
            forged_id = pipeline._sha(pipeline._bytes(forged))
            self.assertEqual("blocked", self.invoke("mouth-repair-plan", *params,
                "--lip-review-id", forged_id, "--lip-review-evidence", json.dumps(forged),
                "--confirm-lip-defect")[1]["status"])
            inspect.return_value = {"status":"needs_review","measurement_status":"changed"}
            self.assertEqual("blocked", self.invoke("mouth-repair-plan", *approved)[1]["status"])
            recipe.assert_not_called()
            inspect.return_value = {"status":"needs_review"}
            self.assertEqual("ready", self.invoke("mouth-repair-plan", *approved)[1]["status"])
            self.assertEqual(recipe.call_args.kwargs["lip_review"]["lip_review_id"], review_id)
            self.assertEqual("ready", self.invoke("mouth-repair-apply", "3"*64, *approved)[1]["status"])
            callback = apply.call_args.kwargs["validate_current"]
            self.assertTrue(callback())
            self.audio["offset_seconds"] += 0.25
            with self.assertRaises(pipeline.Blocked):
                callback()
            self.assertEqual("blocked", self.invoke("mouth-repair-plan", *approved)[1]["status"])
            self.candidate["artifact"]["sha256"] = "9" * 64
            with self.assertRaises(pipeline.Blocked):
                callback()

    def test_silence_has_review_scope_without_dsp(self):
        self.dialogue.update(mode="none", audio=None, speaker=None, mouth_visible=False, windows=[])
        with patch("ai_studio.core.production.lip_sync_qc.inspect_lip_sync") as inspect:
            rc, result = self.invoke("lip-qc")
        self.assertEqual(2, rc)
        self.assertEqual("needs_review", result["status"])
        self.assertIsNone(result["lip_review_scope"]["audio"])
        self.assertEqual("none", result["lip_review_scope"]["mode"])
        inspect.assert_not_called()

    def test_repair_id_is_bound_to_exact_audio_scope(self):
        from ai_studio.core.production import mouth_repair, video_commands

        def scope():
            with patch("ai_studio.core.production.lip_sync_qc.inspect_lip_sync", return_value={"status":"needs_review"}):
                result = video_commands.lip_qc(self.root, 1, self.aid)
            return {**{key: result[key] for key in ('lip_review_scope','lip_scope_id','lip_review_id','lip_review_evidence')},
                    "human_confirmed_defect": True}

        first = scope()
        self.audio["offset_seconds"] += 0.25
        second = scope()
        original, change, matte = (self.root / f for f in ("candidate.mkv", "patch.mkv", "mask.png"))
        candidate_record = {key: self.candidate[key] for key in
                            ("plan_id", "route_id", "attempt_id", "render_id", "shot_id")}
        candidate_record.update(path="candidate.mkv", sha256="e" * 64)
        patch_pin = {"path": "patch.mkv", "sha256": "1" * 64}
        mask_pin = {"path": "mask.png", "sha256": "2" * 64}
        props = {"width": 32, "height": 32, "frames": 64, "fps": "24", "codec": "ffv1", "audio_streams": 0}
        pins = {patch_pin["path"]: (change, patch_pin), mask_pin["path"]: (matte, mask_pin)}
        hashes = {original: candidate_record["sha256"], change: patch_pin["sha256"], matte: mask_pin["sha256"]}
        with (patch.object(mouth_repair, "_candidate", return_value=(original, candidate_record)),
              patch.object(mouth_repair, "_pinned", side_effect=lambda _root, rec: pins[rec["path"]]),
              patch.object(mouth_repair.os.path, "samefile", return_value=False),
              patch.object(mouth_repair, "_probe", return_value=props),
              patch.object(mouth_repair, "_matte", return_value=(None, [10, 10, 14, 14])),
              patch.object(mouth_repair, "sha256_file", side_effect=lambda file: hashes[file])):
            def describe(review):
                return mouth_repair.plan_mouth_repair(self.root, self.candidate, patch_pin, mask_pin,
                                                     start_frame=2, end_frame=5, lip_review=review)
            a, b = describe(first), describe(second)
            self.assertEqual("ready", a["status"], a)
            self.assertEqual("ready", b["status"], b)
            self.assertNotEqual(a["repair_id"], b["repair_id"])
            self.assertEqual(a["lip_review"], first)
            self.assertEqual("blocked", describe({**second, "lip_review_id": first["lip_review_id"]})["status"])
