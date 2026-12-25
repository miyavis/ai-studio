"""Offline tests for the shared pipeline primitives."""
import tempfile
import unittest
from pathlib import Path

from ai_studio.core.project.pipeline import (
    has_failures,
    print_status_summary,
    run_pipeline,
    temporary_work_dir,
)


class RunPipelineTests(unittest.TestCase):
    def test_failed_shot_stops_before_next_stage(self):
        called = []

        def failed_frame(project, state):
            state["status"]["首帧_1"] = "failed"

        with self.assertRaisesRegex(RuntimeError, "首帧_1"):
            run_pipeline(self.project, [
                ("frames", failed_frame),
                ("video", lambda project, state: called.append("video")),
            ])
        self.assertEqual(called, [])
    def setUp(self):
        self.project = {
            "music": {"duration": 9.0, "lyrics": "[verse]\n一句歌词"},
            "shots": [
                {"shot_id": 1, "duration": 4.0, "h3_motion_prompt": "pan"},
                {"shot_id": 2, "duration": 5.0, "h3_motion_prompt": "zoom", "narration": "一句歌词"},
            ],
        }

    def test_stages_run_in_order_and_share_state(self):
        calls = []

        def first(project, state):
            calls.append("first")
            self.assertIs(project, self.project)
            state["value"] = 42

        def second(project, state):
            calls.append("second")
            self.assertEqual(state["value"], 42)

        result = run_pipeline(self.project, [("first", first), ("second", second)], "mv.json")
        self.assertEqual(calls, ["first", "second"])
        self.assertEqual(result["value"], 42)
        self.assertEqual(result["status"], {"first": "success", "second": "success"})

    def test_validation_runs_before_any_stage(self):
        calls = []

        def stage(project, state):
            calls.append("stage")

        bad = dict(self.project, shots=[])
        with self.assertRaises(ValueError):
            run_pipeline(bad, [("stage", stage)], "bad.json")
        self.assertEqual(calls, [])

    def test_preexisting_state_is_reused(self):
        state = {"seed": 7}

        def stage(project, shared):
            self.assertIs(shared, state)
            shared["seed"] += 1

        self.assertIs(run_pipeline(self.project, [("stage", stage)], "mv.json", state=state), state)
        self.assertEqual(state["seed"], 8)


    def test_stage_failure_is_recorded_and_reraised(self):
        def broken(project, state):
            raise RuntimeError("boom")

        state = {}
        with self.assertRaisesRegex(RuntimeError, "boom"):
            run_pipeline(self.project, [("broken", broken)], "mv.json", state=state)
        self.assertEqual(state["status"]["broken"], "failed")
        self.assertIn("broken: boom", state["errors"])
        self.assertTrue(has_failures(state))

    def test_summary_and_failure_detection(self):
        state = {"status": {"首帧_1": "success", "视频_2": "failed"}, "errors": []}
        self.assertTrue(has_failures(state))
        self.assertFalse(has_failures({"status": {"ok": "success"}, "errors": []}))
        print_status_summary(state)  # smoke: must not raise

    def test_temporary_work_dir_cleans_only_its_own_scratch(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "_compose"
            root.mkdir()
            (root / "keep.txt").write_text("keep", encoding="utf-8")
            with temporary_work_dir(root) as scratch:
                (scratch / "temp.txt").write_text("temp", encoding="utf-8")
                created = scratch
            self.assertFalse(created.exists())
            self.assertTrue((root / "keep.txt").exists())
            self.assertEqual(list(root.iterdir()), [root / "keep.txt"])

    def test_temporary_work_dir_preserves_on_error_by_default(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "_compose"
            with self.assertRaisesRegex(RuntimeError, "stop"):
                with temporary_work_dir(root) as scratch:
                    created = scratch
                    raise RuntimeError("stop")
            self.assertTrue(created.exists())

    def test_temporary_work_dir_cleans_on_error_when_requested(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "_compose"
            with self.assertRaisesRegex(RuntimeError, "stop"):
                with temporary_work_dir(root, preserve_on_error=False) as scratch:
                    created = scratch
                    raise RuntimeError("stop")
            self.assertFalse(created.exists())


if __name__ == "__main__":
    unittest.main()
