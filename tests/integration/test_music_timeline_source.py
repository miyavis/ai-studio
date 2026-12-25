"""Exercise timeline against the real project-local music ledger and ffprobe."""
from __future__ import annotations

from contextlib import redirect_stdout
import hashlib
import io
import json
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory
import unittest
import wave

from ai_studio.cli import music, mv_timeline
from ai_studio.core.music_timeline import TimelineError, require_approved_timeline
from tests.unit.test_music_timeline import _project


@unittest.skipUnless(shutil.which("ffprobe"), "需要 ffprobe 验证本地测试音轨")
class MusicTimelineSourceIntegration(unittest.TestCase):
    def _call(self, root, *args, entry=mv_timeline.main):
        output = io.StringIO()
        with redirect_stdout(output):
            code = entry([str(root), *args])
        result = json.loads(output.getvalue())
        self.assertEqual(0, code, result)
        return result

    def _source(self, root, name, sample):
        path = root / name
        with wave.open(str(path), "wb") as wav:
            wav.setparams((1, 2, 8000, 0, "NONE", "not compressed"))
            wav.writeframes(sample.to_bytes(2, "little") + bytes(15 * 8000 * 2 - 2))
        return hashlib.sha256(path.read_bytes()).hexdigest()

    def test_real_music_reselection_does_not_reactivate_historical_timing(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            (root / "project.json").write_text(json.dumps(_project(), ensure_ascii=False), encoding="utf-8")
            first_sha = self._source(root, "first.wav", 0)
            first = self._call(root, "import", "first.wav", first_sha, "--authorized", entry=music.main)
            track = self._call(root, "approve", first["candidate_id"], first_sha, entry=music.main)
            plan = self._call(root, "plan")
            self.assertEqual(first_sha, plan["audio"]["sha256"])
            self.assertEqual(track["approval_id"], plan["audio"]["approval_id"])
            self.assertEqual("approved", self._call(root, "approve", plan["timeline_id"])["status"])
            self.assertEqual(plan, require_approved_timeline(root))
            second_sha = self._source(root, "second.wav", 1)
            second = self._call(root, "import", "second.wav", second_sha, "--authorized", entry=music.main)
            replacement = self._call(root, "approve", second["candidate_id"], second_sha, "--replace",
                                     "--expected-approval-id", track["approval_id"], entry=music.main)
            self.assertEqual("needs_approval", self._call(root, "status")["status"])
            with self.assertRaisesRegex(TimelineError, "计划不一致"):
                require_approved_timeline(root, expected_timeline_id=plan["timeline_id"])
            self._call(root, "approve", first["candidate_id"], first_sha, "--replace",
                       "--expected-approval-id", replacement["approval_id"], entry=music.main)
            state = self._call(root, "status")
            self.assertEqual("needs_approval", state["status"])
            self.assertEqual(first_sha, state["timeline"]["audio"]["sha256"])
            self.assertNotEqual(track["approval_id"], state["timeline"]["audio"]["approval_id"])
            self.assertNotEqual(plan["timeline_id"], state["timeline"]["timeline_id"])


if __name__ == "__main__":
    unittest.main()
