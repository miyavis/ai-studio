"""Offline checks for the opt-in fixed edit and its series voice profile."""
import unittest
from pathlib import Path
from unittest.mock import patch

from tests.fixtures import legacy_comic as comic


class LockedComicTests(unittest.TestCase):
    def setUp(self):
        self.project = dict(locked_comic=True, voice_seed=880000, voice_design={
            "林见": "冷静清晰的青年女声", "周岚": "温和的中年女声",
        })
        self.shot = dict(shot_id=1, speaker="林见", narration="少七秒。", duration=5, lip_sync=False)
        self.project.update(shots=[self.shot], music=dict(duration=5, lyrics="[Instrumental]"))

    def test_named_design_reaches_real_workflow(self):
        p = self.project
        wf = comic.load_json_tolerant(comic._select_qwen3_workflow_path(p))
        seen = set()
        for name, design in p["voice_design"].items():
            self.shot["speaker"] = name
            comic.validate_locked_comic(p)
            req = comic._voice_request(self.shot, p["voice_design"], p["voice_seed"])
            built = comic._build_qwen3_workflow(wf, 1, req["clean_text"], req["instruct"],
                                                 req["seed"], req["preset"])
            node = next(v for v in built.values() if v["class_type"] == "Qwen3VoiceDesign")
            ref = node["inputs"]["instruct"]
            self.assertEqual(built[str(ref[0])]["inputs"]["text"], design)
            seen.add(design)
        self.assertEqual(len(seen), 2)

    def test_fail_closed(self):
        for changes in [dict(speaker="女孩"), dict(lip_sync=True), dict(duration=3),
                        dict(duration=15.01), dict(duration=None)]:
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                comic.validate_locked_comic(dict(self.project, shots=[dict(self.shot, **changes)],
                                                  music=dict(duration=changes.get("duration", 5))))
        for changes in [dict(music={}), dict(music=dict(duration=150)), dict(tts_engine="edge"),
                        dict(voice_presets={"林见": "Serena"})]:
            with self.assertRaises(ValueError):
                comic.validate_locked_comic(dict(self.project, **changes))
        comic.validate_locked_comic(dict(shots=[dict(duration=3)]))

    def test_failed_local_voice_does_not_fall_back(self):
        with (patch.object(Path, "mkdir"), patch.object(comic, "_find_voice", return_value=None),
              patch.object(comic, "_qwen3_tts_batch", return_value={})):
            with self.assertRaisesRegex(RuntimeError, "云端回退"):
                comic.step1b_generate_voices(self.project, [self.shot], Path("output"))

    def test_voice_must_fit_locked_shot(self):
        with (patch.object(Path, "mkdir"), patch.object(comic, "_find_voice", return_value=Path(__file__)),
              patch.object(comic, "media_dur", return_value=4.8)):
            with self.assertRaisesRegex(ValueError, "超出锁定镜长"):
                comic.step1b_generate_voices(self.project, [self.shot], Path("output"))
