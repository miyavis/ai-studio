"""Offline tests for project.json validation rules."""
import unittest
from pathlib import Path

from core.comfy_client import load_json_tolerant
from core.project import validate_project

FIXTURES = Path(__file__).parent / "fixtures"


def _shot(sid, duration=4.0, narration="", motion="camera pans right"):
    shot = {"shot_id": sid, "duration": duration, "h3_motion_prompt": motion}
    if narration:
        shot["narration"] = narration
    return shot


def _mv(durations=(7.5, 4.0), narrations=("", "歌词一句")):
    return {
        "title": "测试歌曲",
        "music": {
            "duration": sum(durations),
            "lyrics": "[Intro]\n\n[verse]\n" + "\n".join(
                n for n in narrations if n
            ),
        },
        "shots": [
            _shot(i + 1, d, n) for i, (d, n) in enumerate(zip(durations, narrations))
        ],
    }


def _comic():
    return {
        "title": "测试漫剧 · 第1集",
        "music": {"duration": 120, "lyrics": "[Instrumental]"},
        "shots": [_shot(1, 5), _shot(2, 5)],
    }


class ValidateProjectTests(unittest.TestCase):
    def test_valid_mv_passes(self):
        project = _mv()
        self.assertIs(validate_project(project, "mv.json"), project)

    def test_valid_comic_skips_lyric_rules(self):
        project = _comic()
        self.assertIs(validate_project(project, "comic.json"), project)

    def test_missing_motion_prompt_reports_field_path(self):
        project = _comic()
        del project["shots"][1]["h3_motion_prompt"]
        with self.assertRaises(ValueError) as ctx:
            validate_project(project, "comic.json")
        self.assertIn("comic.json: shots[1].h3_motion_prompt", str(ctx.exception))

    def test_duplicate_shot_id(self):
        project = _comic()
        project["shots"][1]["shot_id"] = 1
        with self.assertRaises(ValueError) as ctx:
            validate_project(project, "comic.json")
        self.assertIn("重复", str(ctx.exception))

    def test_duration_sum_must_match_music(self):
        project = _mv()
        project["music"]["duration"] = 99.0
        with self.assertRaises(ValueError) as ctx:
            validate_project(project, "mv.json")
        self.assertIn("时长总和", str(ctx.exception))

    def test_narration_count_must_match_lyric_lines(self):
        project = _mv()
        project["shots"][1]["narration"] = ""
        with self.assertRaises(ValueError) as ctx:
            validate_project(project, "mv.json")
        self.assertIn("narration 条数", str(ctx.exception))

    def test_duration_must_be_finite_positive_number(self):
        for bad in (0, -1, True, "abc", float("nan")):
            with self.subTest(bad=bad):
                project = _comic()
                project["shots"][0]["duration"] = bad
                with self.assertRaises(ValueError) as ctx:
                    validate_project(project, "comic.json")
                self.assertIn("shots[0].duration", str(ctx.exception))

    def test_music_duration_type_checked(self):
        project = _comic()
        project["music"]["duration"] = "long"
        with self.assertRaises(ValueError):
            validate_project(project, "comic.json")

    def test_music_must_be_object(self):
        project = _comic()
        project["music"] = []
        with self.assertRaises(ValueError) as ctx:
            validate_project(project, "comic.json")
        self.assertIn("music 必须是对象", str(ctx.exception))

    def test_root_and_shots_shape(self):
        with self.assertRaises(ValueError):
            validate_project([], "bad.json")
        with self.assertRaises(ValueError):
            validate_project({"shots": []}, "bad.json")

    def test_h3_ambience_gain_must_be_finite_number(self):
        for bad in ("loud", True, False, float("inf"), float("-inf"), float("nan")):
            with self.subTest(bad=bad):
                project = _comic()
                project["h3_ambience_gain_db"] = bad
                with self.assertRaises(ValueError) as ctx:
                    validate_project(project, "comic.json")
                self.assertIn("h3_ambience_gain_db", str(ctx.exception))
        project = _comic()
        project["h3_ambience_gain_db"] = -18.5
        self.assertIs(validate_project(project, "comic.json"), project)


class SampleFixtureTests(unittest.TestCase):
    def test_mv_sample_is_valid_and_backward_compatible(self):
        path = FIXTURES / "project.sample.json"
        project = load_json_tolerant(path)
        self.assertIs(validate_project(project, str(path)), project)

    def test_comic_sample_is_valid(self):
        path = FIXTURES / "comic.sample.json"
        project = load_json_tolerant(path)
        self.assertIs(validate_project(project, str(path)), project)


if __name__ == "__main__":
    unittest.main()
