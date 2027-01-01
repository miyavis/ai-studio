"""Offline audience-review contracts."""
from contextlib import redirect_stdout
from hashlib import sha256
from io import StringIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from ai_studio.cli.production import main
from ai_studio.core.production.audience import review


class AudienceTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name)

    def make(self, category, shots, **prod):
        root = self.base / category / "demo"
        root.mkdir(parents=True)
        data = {"type": "mv" if category == "short" else category,
                "production": prod, "shots": shots}
        (root / "project.json").write_text(json.dumps(data), encoding="utf-8")
        return root

    def test_comic_gap_is_not_measured_silence(self):
        shots = [{"shot_id": i, "scene_id": "room", "duration": 4} for i in range(1, 6)]
        for index in [0, 4]:
            shots[index]["production"] = {"dialogue": {"windows": [{"start_seconds": 0, "end_seconds": 1}]}}
        root = self.make("comic", shots[::-1])
        with redirect_stdout(StringIO()) as output:
            self.assertEqual(main([str(root), "audience-review"]), 0)
        result = json.loads(output.getvalue())
        self.assertEqual(result["status"], "advisory")
        self.assertEqual(result["audio"]["status"], "not_requested")
        findings = {f["code"]: f for f in result["findings"]}
        self.assertEqual(findings["dialogue_gap"]["shot_ids"], [1, 2, 3, 4])
        self.assertIn("same_scene", findings)
        self.assertIn("equal_cuts", findings)
        self.assertNotIn("quiet", findings)
        self.assertEqual(list(root.iterdir()), [root / "project.json"])

    def test_missing_dialogue_evidence(self):
        root = self.make("comic", [{"shot_id": 1, "duration": 12, "narration": "Yes"}])
        codes = {f["code"] for f in review(root)["findings"]}
        self.assertIn("unknown_dialogue", codes)
        self.assertNotIn("dialogue_gap", codes)

    def test_mv_marker_and_estimate(self):
        root = self.make("mv", [{"shot_id": 1, "duration": 2}], enabled=True, kind="mv",
                         director={"schema_version": 1, "phase": "stills", "video_workflow": "pika-dialogue-take"},
                         timeline={"markers": [{"time": 1, "label": "chorus"}]})
        report = review(root)
        self.assertIn("inside_cue", {f["code"] for f in report["findings"]})
        self.assertEqual(report["cuts"][0]["edit_frames"], 48)
        self.assertEqual(report["cuts"][0]["estimated_render_frames"], 107)

    def test_short_transition_across_fractional_boundary(self):
        root = self.make("short", [{"shot_id": i, "duration": 4.03} for i in (1, 2)])
        report = review(root)
        self.assertEqual(report["category"], "short")
        self.assertEqual([c["edit_frames"] for c in report["cuts"]], [97, 96])
        self.assertEqual([f["shot_ids"] for f in report["findings"] if f["code"] == "transition"], [[1, 2]])

    def test_bad_export_id_blocks_without_writes(self):
        root = self.make("short", [{"shot_id": 1, "duration": 4}])
        with redirect_stdout(StringIO()):
            self.assertEqual(main([str(root), "audience-review", "--export-id", "../fake"]), 2)
        self.assertFalse((root / "output").exists())

    def test_master_binding_and_change_detection(self):
        root = self.make("mv", [{"shot_id": 1, "duration": 4}])
        media = root / "test.mp4"
        media.write_bytes(b"test")
        record = dict(export_id="a"*64, production_plan_id="b"*64, relpath=media.name,
                      sha256=sha256(media.read_bytes()).hexdigest(), fps=24, frames=96,
                      cuts=[dict(shot_id=1, start_frame=0, end_frame=96)])
        plan = dict(project_sha256="stale", shots=[{"route": {"render_frames": 107}}])
        with patch("ai_studio.core.postprocess.evidence.export_record", return_value=record),                 patch("ai_studio.core.production.director_phase._approved_review", return_value=plan),                 patch("ai_studio.core.production.audience.analyze_audio") as audio:
            with self.assertRaises(ValueError):
                review(root, record["export_id"])
            audio.assert_not_called()
            plan["project_sha256"] = sha256((root / "project.json").read_bytes()).hexdigest()
            audio.return_value = {"status": "measured", "intervals": [{"start": 2, "end": 4}]}
            report = review(root, record["export_id"])
            self.assertIn("quiet", {f["code"] for f in report["findings"]})
            self.assertEqual(report["cuts"][0]["planned_render_frames"], 107)
            audio.side_effect = lambda path, **kw: path.write_bytes(b"changed")
            with self.assertRaises(ValueError):
                review(root, record["export_id"])
