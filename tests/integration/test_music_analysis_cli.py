from array import array
from contextlib import redirect_stdout
import io
import json
from pathlib import Path
import shutil
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
import wave

from ai_studio.cli import music_analysis
from ai_studio.core.asset_tasks.ledger import storage
from ai_studio.core.music import approve, import_audio, selected_track
from ai_studio.core.music_analysis import analyze, apply_analysis, analysis_status
from ai_studio.core.music_timeline import timeline_status
from tests.unit.test_music_timeline import _project


@unittest.skipUnless(shutil.which("ffprobe") and shutil.which("ffmpeg"), "真实解码需要 ffmpeg/ffprobe")
class MusicAnalysisTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.project = _project()
        self.project["production"]["timeline"] = {"mode": "music"}
        self.project["production"]["flow"]["sections"] = []
        self.project["music"]["lyrics"] = "[verse]\n原创行一\n原创副歌\n原创副歌"
        self.save()
        self._select("click.wav", 18000)

    def save(self):
        (self.root / "project.json").write_text(json.dumps(self.project, ensure_ascii=False), encoding="utf-8")

    def _select(self, name, sample):
        signal = array("h", [0]) * (16000 * 15)
        for time in range(4000, len(signal), 8000):
            signal[time:time + 160] = array("h", [sample, -sample]) * 80
        if sys.byteorder != "little":
            signal.byteswap()
        p = self.root / name
        with wave.open(str(p), "wb") as f:
            f.setparams((1, 2, 16000, 0, "NONE", "not compressed"))
            f.writeframes(signal.tobytes())
        sha = storage.sha(p.read_bytes())
        candidate = import_audio(self.root, name, sha, authorized=True)
        active = selected_track(self.root, required=False)
        self.track = approve(self.root, candidate["candidate_id"], sha,
                             replace=active is not None,
                             expected_approval_id=active["approval_id"] if active else None)

    def transcript(self):
        payload = {"schema_version": 1, "audio_sha256": self.track["sha256"],
                   "approval_id": self.track["approval_id"], "segments": [
                       {"start_seconds": 2., "end_seconds": 3.1, "text": "原创行一"},
                       {"start_seconds": 5., "end_seconds": 6.2, "text": "原创副歌"},
                       {"start_seconds": 11., "end_seconds": 12.6, "text": "原创副歌"}]}
        (self.root / "timed.json").write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        return payload["segments"]

    def cli(self, *args):
        stream = io.StringIO()
        with redirect_stdout(stream):
            code = music_analysis.main([str(self.root), *args])
        result = json.loads(stream.getvalue())
        self.assertEqual(0, code, result)
        return result

    def test_real_decode_and_imported_timing_through_cli(self):
        self.transcript()
        before = (self.root/"project.json").read_bytes()
        draft = self.cli("analyze", "--transcript", "timed.json")
        self.assertEqual(before, (self.root/"project.json").read_bytes())
        self.assertAlmostEqual(120, draft["tempo"]["bpm"], delta=3)
        self.assertEqual(3, draft["asr"]["matched_lyric_lines"])
        self.assertEqual("ready", self.cli("status")["status"])
        self.assertEqual(draft, self.cli("show", draft["analysis_id"]))
        applied = self.cli("apply", draft["analysis_id"], draft["project_revision"])
        self.assertEqual("updated", applied["status"])
        self.assertEqual(set(draft["proposed"]), set(applied["applied_fields"]))
        self.assertEqual("needs_approval", timeline_status(self.root)["status"])
        self.assertEqual(before, (self.root / applied["project_backup"]).read_bytes())
        self.assertEqual("empty", self.cli("status")["status"])

    def test_manual_rows_preserved_and_explicit_replacement_rejected(self):
        self.project["production"]["timeline"]["markers"] = [
            {"time": 3, "label": "人工保留", "kind": "cue"}]
        self.save()
        draft = analyze(self.root)
        self.assertIn("markers", draft["preserved_fields"])
        with self.assertRaisesRegex(ValueError, "手工"):
            apply_analysis(self.root, draft["analysis_id"], draft["project_revision"], fields=["markers"])
        apply_analysis(self.root, draft["analysis_id"], draft["project_revision"])
        after = json.loads((self.root/"project.json").read_bytes())
        self.assertEqual(self.project["production"]["timeline"]["markers"],
                         after["production"]["timeline"]["markers"])

    def test_stale_project_and_replaced_song_block_apply(self):
        draft = analyze(self.root)
        self.project["title"] = "新修订"
        self.save()
        with self.assertRaisesRegex(ValueError, "修订"):
            apply_analysis(self.root, draft["analysis_id"], draft["project_revision"])
        draft = analyze(self.root)
        self._select("new-click.wav", 12000)
        with self.assertRaisesRegex(ValueError, "定稿"):
            apply_analysis(self.root, draft["analysis_id"], draft["project_revision"])

    def test_change_during_analysis_does_not_publish(self):
        from ai_studio.core.music_analysis import propose
        def concurrent_change(*args, **kwargs):
            result = propose(*args, **kwargs)
            self.project["title"] = "分析中改稿"
            self.save()
            return result
        with patch("ai_studio.core.music_analysis.propose", side_effect=concurrent_change):
            with self.assertRaisesRegex(ValueError, "工程修订"):
                analyze(self.root)
        self.assertEqual("empty", analysis_status(self.root)["status"])

    def test_optional_local_asr_mock_exact_timings_and_no_network_fallback(self):
        segments = self.transcript()
        with patch("ai_studio.core.music_analysis.analysis._local_asr", return_value=segments) as mocked:
            draft = analyze(self.root, local_asr_model="explicit-local-weights")
        mocked.assert_called_once()
        self.assertEqual("local_asr_review_required", draft["asr"]["status"])
        self.assertEqual(segments, draft["proposed"]["captions"])


if __name__ == "__main__":
    unittest.main()
