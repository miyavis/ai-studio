import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
import wave

from ai_studio.cli import mv_timeline
from ai_studio.core.music_timeline import (
    TimelineError,
    approve_timeline,
    compile_timeline,
    plan_timeline,
    require_approved_timeline,
    subtitle_documents,
    timeline_status,
)


def _track(*, duration=15, approval="b" * 32):
    return {"candidate_id": "a" * 32, "approval_id": approval, "duration": duration,
            "relpath": "output/music/candidates/source.wav", "sha256": "c" * 64,
            "route_id": "imported", "mode": "song"}


def _project():
    return {
        "title": "Silent synthetic timeline",
        "production": {
            "enabled": True, "kind": "mv", "fps": 24,
            "flow": {"enabled": True, "mode": "mv", "sections": [
                {"id": "intro", "start_seconds": 0, "end_seconds": 3},
                {"id": "chorus-1", "label": "Chorus", "start_seconds": 3, "end_seconds": 7},
                {"id": "bridge", "start_seconds": 7, "end_seconds": 11},
                {"id": "chorus-2", "label": "Chorus", "start_seconds": 11, "end_seconds": 15},
            ]},
            "timeline": {
                "mode": "music",
                "markers": [{"time": 5, "kind": "beat", "label": "Cut"},
                            {"time": 0, "kind": "bar", "label": "Opening"}],
                "phrases": [{"id": "first", "start_seconds": 4, "end_seconds": 6},
                            {"id": "second", "start_seconds": 6, "end_seconds": 8}],
                "captions": [{"start_seconds": 4, "end_seconds": 6, "text": "原创字样"},
                             {"start_seconds": 6.1, "end_seconds": 7, "text": "画面不依附这句"},
                             {"start_seconds": 11.01, "end_seconds": 13, "text": "原创字样"}],
            },
        },
        # Canonical order is by shot_id, not JSON list position. Lyrics and
        # generation intent intentionally do not correspond to cut count.
        "music": {"lyrics": "[verse]\n制作说明\n示例文字"},
        "shots": [{"shot_id": 3, "duration": 5, "narration": ""},
                  {"shot_id": 1, "duration": 5, "narration": ""},
                  {"shot_id": 2, "duration": 5, "narration": ""}],
    }


class MusicTimelineModelTests(unittest.TestCase):
    def test_independent_cues_and_repeated_sections(self):
        result = compile_timeline(_project(), _track())
        self.assertEqual([1, 2, 3], [shot["shot_id"] for shot in result["shots"]])
        self.assertEqual([120, 120, 120], [shot["frames"] for shot in result["shots"]])
        self.assertEqual(["intro", "chorus-1"], result["shots"][0]["section_ids"])
        self.assertEqual(["chorus-1", "bridge"], result["shots"][1]["section_ids"])
        self.assertEqual([1, 2], result["phrases"][0]["shot_ids"])
        self.assertEqual([2], result["phrases"][1]["shot_ids"])
        self.assertEqual([0, 120], [marker["frame"] for marker in result["markers"]])
        self.assertEqual(result["captions"][0]["text"], result["captions"][2]["text"])
        artifacts = subtitle_documents(result, "unit")
        srt = artifacts["字幕.srt"].decode()
        self.assertIn("00:00:04,000 --> 00:00:06,000", srt)  # cross a cut
        self.assertIn("00:00:06,100 --> 00:00:07,000", srt)
        self.assertNotIn("制作说明", srt)
        self.assertEqual(2, srt.count("原创字样"))
        self.assertIn("[00:11.01]原创字样", artifacts["MV同步歌词.lrc"].decode())
        self.assertIn("2\t5.000000\t10.000000\t5.000000\t120\t240",
                      artifacts["分镜切点表.txt"].decode())

    def test_cumulative_half_up_and_subframe_drift(self):
        p = _project()
        for s in p["shots"]:
            s["duration"] = 5.020833333333334
        p["production"]["flow"]["sections"][-1]["end_seconds"] = 15.0625
        result = compile_timeline(p, _track(duration=15.0625))
        self.assertEqual([121, 120, 121], [shot["frames"] for shot in result["shots"]])
        self.assertEqual(362, result["total_frames"])
        self.assertAlmostEqual(1/48, result["frame_quantization_seconds"])
        for shot, following in zip(result["shots"], result["shots"][1:]):
            self.assertEqual(shot["end_frame"], following["start_frame"])
        # Replacing the music with the same approximate rounded length can
        # still be rejected when authored cuts have > half-frame drift.
        for s in p["shots"]:
            s["duration"] = 5.04
        with self.assertRaisesRegex(TimelineError, "末帧"):
            compile_timeline(p, _track(duration=15.0625))

    def test_real_approved_audio_separate_from_requested_duration(self):
        p = _project()
        p["music"]["duration"] = 90
        self.assertEqual(15, compile_timeline(p, _track())["duration_seconds"])

        p["music"]["source_file"] = "output/old-song.flac"
        with self.assertRaisesRegex(TimelineError, "source_file"):
            compile_timeline(p, _track())
        del p["music"]["source_file"]
        p["production"]["flow"]["audio"] = {
            "path": _track()["relpath"], "sha256": _track()["sha256"], "duration_seconds": 15,
            "approved": True, "offset_seconds": 0}
        self.assertEqual(15, compile_timeline(p, _track())["duration_seconds"])
        with self.assertRaisesRegex(TimelineError, "flow.audio"):
            compile_timeline(p, {**_track(), "sha256": "d" * 64})

    def test_short_director_shots_keep_exact_music_cuts(self):
        p = _project()
        baseline = compile_timeline(p, _track())
        p["production"]["director"] = {"schema_version": 1, "phase": "stills",
                                         "video_workflow": "h3-director-i2v"}
        self.assertEqual(compile_timeline(p, _track()), baseline)
        for shot, seconds in zip(p["shots"], (10.5, 1.5, 3)):
            shot["duration"] = seconds
        result = compile_timeline(p, _track())
        self.assertEqual([36, 72, 252], [shot["frames"] for shot in result["shots"]])
        self.assertEqual([0, 36, 108], [shot["start_frame"] for shot in result["shots"]])
        p["shots"][1]["duration"] = 1.49
        with self.assertRaisesRegex(TimelineError, "1.5"):
            compile_timeline(p, _track())

    def test_legacy_audio_mirror_requires_explicit_identical_approved_full_window(self):
        p = _project()
        mirror = {"path": _track()["relpath"], "sha256": _track()["sha256"],
                  "duration_seconds": 15, "approved": True, "offset_seconds": 0}
        flow = p["production"]["flow"]
        for edit in ({"approved": False}, {"approved": 1}, {"offset_seconds": 7},
                     {"offset_seconds": True}, {"duration_seconds": 14.99}, {"source": "old"}):
            with self.subTest(edit=edit):
                flow["audio"] = mirror | edit
                with self.assertRaisesRegex(ValueError, "flow.audio"):
                    compile_timeline(p, _track())
        for missing in ("approved", "offset_seconds"):
            flow["audio"] = {k: v for k, v in mirror.items() if k != missing}
            with self.assertRaisesRegex(ValueError, "flow.audio"):
                compile_timeline(p, _track())
        flow["audio"] = mirror
        p["music"]["source_file"] = mirror["path"]
        self.assertEqual(15, compile_timeline(p, _track())["duration_seconds"])

    def test_revision_bound_to_music_and_edits_but_not_visual_style(self):
        p = _project()
        baseline = compile_timeline(p, _track())
        p["shots"][0]["keyframe_t2i_prompt"] = "New lens"
        p["style_suffix"] = "Synthetic style"
        self.assertEqual(baseline, compile_timeline(p, _track()))
        changed_source = compile_timeline(p, _track(approval="e" * 32))
        self.assertEqual(baseline["editorial_revision"], changed_source["editorial_revision"])
        self.assertNotEqual(baseline["timeline_id"], changed_source["timeline_id"])
        p["production"]["timeline"]["markers"][0]["time"] += 0.001
        new = compile_timeline(p, _track())
        self.assertEqual(baseline["markers"][-1]["frame"], new["markers"][-1]["frame"])
        self.assertNotEqual(baseline["editorial_revision"], new["editorial_revision"])

    def test_bad_intervals_inputs_and_markers_fail_closed(self):
        cases = [
            (lambda p: p["production"]["flow"]["sections"][1].update(start_seconds=3.01), "无缝"),
            (lambda p: p["production"]["flow"]["sections"][1].update(start_seconds=2.99), "无缝"),
            (lambda p: p["production"]["flow"]["sections"][1].update(id="intro"), "重复"),
            (lambda p: p["production"]["timeline"]["phrases"][1].update(start_seconds=5), "重叠"),
            (lambda p: p["production"]["timeline"]["captions"][1].update(start_seconds=5), "字幕"),
            (lambda p: p["production"]["timeline"]["captions"][2].update(end_seconds=15.01), "字幕"),
            (lambda p: p["production"]["timeline"]["captions"][0].update(end_seconds=4.0001), "字幕"),
            (lambda p: p["production"]["timeline"]["captions"][2].update(text="a\n\nb"), "单行"),
            (lambda p: p["production"]["timeline"]["markers"][0].update(time=15), "末帧"),
            (lambda p: p["production"]["timeline"]["markers"][0].update(time=14.999), "末帧"),
            (lambda p: p["production"]["timeline"]["markers"][0].update(time=True), "秒数"),
            (lambda p: p["production"]["timeline"]["markers"][0].update(kind="inferred"), "类型"),
            (lambda p: p["shots"][0].update(duration=3.99), "H3"),
            (lambda p: p["shots"][0].update(duration=float("nan")), "秒数"),
            (lambda p: p["shots"][0].update(shot_id=1), "镜号"),
            (lambda p: p["production"].update(fps=True), "24fps"),
            (lambda p: p["production"].update(fps=30), "24fps"),
        ]
        for change, error in cases:
            with self.subTest(error=error):
                p = _project()
                change(p)
                with self.assertRaisesRegex(ValueError, error):
                    compile_timeline(p, _track())
        with self.assertRaisesRegex(TimelineError, "器乐"):
            compile_timeline(_project(), {**_track(), "mode": "sfx"})

    def test_instrumental_without_captions_or_inferred_beats(self):
        p = _project()
        p["production"]["timeline"] = {"mode": "music"}
        result = compile_timeline(p, {**_track(), "mode": "instrumental"})
        self.assertEqual([], result["markers"])
        self.assertEqual([], result["captions"])
        self.assertEqual(b"", subtitle_documents(result, "Instrumental")["字幕.srt"])


class MusicTimelineApprovalTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.raw_path = self.root / "project.json"
        self.project = _project()
        self._save()
        self.track = _track()
        path = self.root / self.track["relpath"]
        path.parent.mkdir(parents=True)
        with wave.open(str(path), "wb") as wav:
            wav.setparams((1, 2, 8000, 0, "NONE", "not compressed"))
            wav.writeframes(bytes(15 * 8000 * 2))
        self.track["sha256"] = hashlib.sha256(path.read_bytes()).hexdigest()
        selection = patch("ai_studio.core.music_timeline.evidence._selected_track", side_effect=self._selected)
        self.selection = selection.start()
        self.addCleanup(selection.stop)

    def _save(self):
        self.raw_path.write_text(json.dumps(self.project, ensure_ascii=False), encoding="utf-8")

    def _selected(self, root):
        path = root / self.track["relpath"]
        if hashlib.sha256(path.read_bytes()).hexdigest() != self.track["sha256"]:
            raise ValueError("approved source bytes changed")
        with wave.open(str(path), "rb") as wav:
            self.assertEqual(self.track["duration"], wav.getnframes() / wav.getframerate())
        return self.track.copy()

    def test_no_write_plan_explicit_approval_and_runtime_recheck(self):
        self.assertEqual("needs_approval", timeline_status(self.root)["status"])
        plan = plan_timeline(self.raw_path)
        self.assertFalse((self.root / "output/music_timeline").exists())
        with self.assertRaisesRegex(TimelineError, "尚未批准"):
            require_approved_timeline(self.root)
        with self.assertRaisesRegex(TimelineError, "已变化"):
            approve_timeline(self.root, "1" * 64)
        self.assertFalse((self.root / "output/music_timeline").exists())
        approved = approve_timeline(self.root, plan["timeline_id"])
        self.assertEqual("approved", approved["status"])
        self.assertEqual(approved, timeline_status(self.root))
        self.assertEqual(plan, require_approved_timeline(self.root, expected_timeline_id=plan["timeline_id"]))
        self.assertEqual(approved, approve_timeline(self.root, plan["timeline_id"]))

    def test_cut_sheet_edits_invalidate_but_visual_only_edits_do_not(self):
        plan = plan_timeline(self.root)
        approve_timeline(self.root, plan["timeline_id"])
        self.project["shots"][0]["character_anchor"] = "Original fictional character"
        self._save()
        self.assertEqual(plan, require_approved_timeline(self.root))
        self.project["production"]["timeline"]["captions"][0]["text"] += "修改"
        self._save()
        self.assertEqual("needs_approval", timeline_status(self.root)["status"])
        with self.assertRaisesRegex(TimelineError, "计划不一致"):
            require_approved_timeline(self.root, expected_timeline_id=plan["timeline_id"])

    def test_reselection_revision_and_changed_source_bytes_falsify_approval(self):
        plan = plan_timeline(self.root)
        approve_timeline(self.root, plan["timeline_id"])
        self.track["approval_id"] = "d" * 32
        self.assertEqual("needs_approval", timeline_status(self.root)["status"])
        (self.root / self.track["relpath"]).write_bytes(b"new source bytes")
        self.assertEqual("blocked", timeline_status(self.root)["status"])
        with self.assertRaisesRegex(ValueError, "approved source bytes changed"):
            require_approved_timeline(self.root)

    def test_mutation_during_approval_not_published(self):
        plan = plan_timeline(self.root)
        checks = 0

        def change_during_confirmation(root):
            nonlocal checks
            checks += 1
            if checks == 2:
                self.project["production"]["timeline"]["markers"][0]["label"] = "New draft"
                self._save()
            return self._selected(root)

        self.selection.side_effect = change_during_confirmation
        with self.assertRaisesRegex(TimelineError, "工程已变化"):
            approve_timeline(self.root, plan["timeline_id"])
        self.assertFalse((self.root / f"output/music_timeline/approvals/{plan['timeline_id']}.json").exists())

    def test_tampered_manifest_fails(self):
        plan = plan_timeline(self.root)
        approve_timeline(self.root, plan["timeline_id"])
        receipt = self.root / f"output/music_timeline/approvals/{plan['timeline_id']}.json"
        # Bool compares equal to 1 in Python, but not to the canonical receipt's bytes.
        receipt.write_bytes(receipt.read_bytes().replace(b'"schema_version":1', b'"schema_version":true'))
        with self.assertRaisesRegex(TimelineError, "证据"):
            require_approved_timeline(self.root)

    def test_cli_dispatch_and_no_mutation_for_legacy(self):
        plan = plan_timeline(self.root)
        with patch("builtins.print") as printed:
            self.assertEqual(0, mv_timeline.main([str(self.root), "plan"]))
            self.assertEqual(plan["timeline_id"], json.loads(printed.call_args[0][0])["timeline_id"])
            self.assertEqual(0, mv_timeline.main([str(self.root), "approve", plan["timeline_id"]]))
            self.assertEqual(0, mv_timeline.main([str(self.root), "status"]))
            self.assertEqual("approved", json.loads(printed.call_args[0][0])["status"])
            del self.project["production"]["timeline"]
            self._save()
            self.assertEqual(0, mv_timeline.main([str(self.root), "status"]))
            self.assertEqual("disabled", json.loads(printed.call_args[0][0])["status"])


if __name__ == "__main__":
    unittest.main()
