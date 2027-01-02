from array import array
import json
from pathlib import Path
import random
import unittest
from tempfile import TemporaryDirectory
from unittest.mock import patch
from types import SimpleNamespace
import sys

from ai_studio.core.music_analysis.beats import measure
from ai_studio.core.music_analysis.transcript import align_lyrics, normalize_segments, import_segments


RATE = 16000


class BeatTests(unittest.TestCase):
    def test_click_pulse_actual_onsets_and_missing_beat_not_filled(self):
        samples = array("h", [0]) * (RATE * 10)
        positions = [4000 + i * 8000 for i in range(20) if i != 7]
        for position in positions:
            samples[position:position + 160] = array("h", [17000, -17000]) * 80
        tempo, markers, _ = measure(samples, RATE, 10.0)
        self.assertAlmostEqual(120, tempo["bpm"], delta=3)
        self.assertGreater(tempo["confidence"], .7)
        self.assertEqual([p / RATE for p in positions], [row["time"] for row in markers])
        self.assertNotIn(3.75, [row["time"] for row in markers])

    def test_fractional_period_does_not_drift_over_long_clip(self):
        duration = 30
        samples = array("h", [0]) * (RATE * duration)
        positions = [round(RATE * (.2 + i * 60 / 91)) for i in range(45)]
        for position in positions:
            samples[position:position + 160] = array("h", [17000, -17000]) * 80
        tempo, markers, _ = measure(samples, RATE, float(duration))
        self.assertAlmostEqual(91, tempo["bpm"], delta=2)
        self.assertGreater(len(markers), 40)
        self.assertAlmostEqual(positions[-1] / RATE, markers[-1]["time"], delta=.025)

    def test_silent_and_seeded_noise_no_invented_beats(self):
        for samples in (array("h", [0]) * RATE * 4,
                        array("h", [random.Random(0).randint(-1500,1500)]) * RATE * 4):
            info, marks, warnings = measure(samples, RATE, 4.)
            self.assertIsNone(info["bpm"])
            self.assertEqual([], marks)
            self.assertTrue(warnings)
        rng = random.Random(3)
        noise = array("h", (rng.randint(-10000, 10000) for _ in range(RATE * 5)))
        info, marks, _ = measure(noise, RATE, 5.)
        self.assertEqual([], marks)
        self.assertIsNone(info["bpm"])


class TranscriptTests(unittest.TestCase):
    def test_repeat_aware_order_merged_lines_without_invented_times(self):
        lyrics = "[verse]\n原创句甲\n原创句乙\n[chorus]\n原创副歌\n间奏说明\n原创副歌"
        src = [{"start_seconds": 1., "end_seconds": 2.9, "text": "原创句甲，原创句乙"},
               {"start_seconds": 4.0, "end_seconds": 5., "text": "原创副歌"},
               {"start_seconds": 6.0, "end_seconds": 6.8, "text": "识别困难"},
               {"start_seconds": 8., "end_seconds": 9., "text": "原创副歌"}]
        cues, report = align_lyrics(lyrics, src)
        self.assertEqual([(x["start_seconds"], x["end_seconds"]) for x in src],
                         [(x["start_seconds"], x["end_seconds"]) for x in cues])
        self.assertEqual(4, report["matched_lyric_lines"])
        self.assertEqual([3], report["unmatched_segment_indices"])
        self.assertEqual(4, len(cues))
        self.assertEqual("原创句甲 原创句乙", cues[0]["text"])
        self.assertNotIn("间奏说明", [c["text"] for c in cues])

    def test_local_worker_never_uses_remote_model_lookup(self):
        from ai_studio.core.music_analysis import local_asr
        with TemporaryDirectory() as folder:
            root = Path(folder)
            model = root / "installed"
            model.mkdir()
            for name in ("config.json", "model.bin", "tokenizer.json"):
                (model / name).write_bytes(b"test marker")
            seen = {}
            class Engine:
                def __init__(self, path, **options):
                    seen.update(path=path, **options)
                def transcribe(self, path, **options):
                    return [SimpleNamespace(start=1.2, end=2.4, text="本地结果")], None
            (root / "sample.wav").touch()  # The mock engine only needs an existing input.
            destination = root / "recognized.json"
            with patch.dict(sys.modules, {"faster_whisper": SimpleNamespace(WhisperModel=Engine)}), patch.dict("os.environ"):
                local_asr.main([str(model), str(root / "sample.wav"), str(destination)])
                import os
                self.assertEqual("1", os.environ["HF_HUB_OFFLINE"])
                self.assertEqual("1", os.environ["TRANSFORMERS_OFFLINE"])
            self.assertEqual(str(model.resolve()), seen["path"])
            self.assertIs(seen["local_files_only"], True)
            self.assertEqual(1.2, json.loads(destination.read_text())[0]["start_seconds"])

    def test_bad_times_mismatch_binding_duplicate_fields_rejected(self):
        segment = {"start_seconds": 1, "end_seconds": 2, "text": "原创句"}
        for invalid in [dict(segment, start_seconds=True), dict(segment, end_seconds=9),
                        dict(segment, text="\n"), dict(segment, end_seconds=1.0001)]:
            with self.assertRaises(ValueError):
                normalize_segments([invalid], 8)
        with self.assertRaises(ValueError):
            normalize_segments([segment, segment], 8)
        with TemporaryDirectory() as folder:
            root = Path(folder)
            track = {"sha256": "a"*64, "approval_id": "b"*32, "duration": 8.}
            path = root / "timed.json"
            record = {"schema_version": 1, "audio_sha256": track["sha256"],
                      "approval_id": track["approval_id"], "segments": [segment]}
            path.write_text(json.dumps(record))
            self.assertEqual(1, len(import_segments(root, "timed.json", track)[0]))
            with self.assertRaises(ValueError):
                import_segments(root, "timed.json", {**track,"approval_id":"c"*32})
            path.write_text('{"schema_version":1,"schema_version":0}')
            with self.assertRaisesRegex(ValueError, "重复"):
                import_segments(root, "timed.json", track)


if __name__ == "__main__":
    unittest.main()
