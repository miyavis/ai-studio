"""Offline tests for project.json validation rules."""
import contextlib
import io
import unittest
from pathlib import Path

from ai_studio.core.comfy.client import load_json_tolerant
from ai_studio.core.project.schema import measure_voice_durations, validate_project

FIXTURES = Path(__file__).parents[1] / "fixtures"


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


class CameraLintTests(unittest.TestCase):
    def test_locked_off_boilerplate_is_rejected(self):
        project = _comic()
        project["shots"][0]["h3_motion_prompt"] = (
            "the girl raises her chin. The camera stays locked off at the same "
            "framing and lens as the first frame, no zoom and no push-in."
        )
        with self.assertRaises(ValueError) as ctx:
            validate_project(project, "comic.json", camera_template="error")
        self.assertIn("锁机位模板", str(ctx.exception))

    def test_shot_without_camera_motion_is_allowed(self):
        project = _comic()
        project["shots"][0]["h3_motion_prompt"] = "the girl raises her chin and looks up."
        self.assertIs(validate_project(project, "comic.json"), project)

    def test_camera_lint_can_be_downgraded_to_a_warning(self):
        project = _comic()
        project["shots"][0]["h3_motion_prompt"] = "the girl raises her chin."
        self.assertIs(
            validate_project(project, "comic.json", camera_template="warn"), project
        )

    def test_official_camera_vocabulary_passes(self):
        project = _comic()
        project["shots"][0]["h3_motion_prompt"] = (
            "the girl raises her chin as the camera pushes in at fast speed."
        )
        self.assertIs(validate_project(project, "comic.json"), project)


class LipSyncLintTests(unittest.TestCase):
    def _project(self, **shot):
        base = {
            "title": "测试漫剧",
            "character_anchor": "a young woman with long black hair",
            "onscreen_speaker": "女主",
            "music": {"duration": 10, "lyrics": "[Instrumental]"},
            "shots": [dict({
                "shot_id": 1,
                "duration": 5.0,
                "h3_motion_prompt": "the girl raises her chin as the camera pushes in.",
            }, **shot)],
        }
        return base

    def test_lip_sync_without_narration_is_rejected(self):
        project = self._project(lip_sync=True, speaker="女主")
        with self.assertRaises(ValueError) as ctx:
            validate_project(project, "comic.json")
        self.assertIn("lip_sync=true", str(ctx.exception))

    def test_lip_sync_for_an_off_screen_speaker_is_rejected(self):
        project = self._project(
            lip_sync=True, speaker="旁白", narration="夜色沉沉，长街尽头亮起一盏孤灯。"
        )
        with self.assertRaises(ValueError) as ctx:
            validate_project(project, "comic.json")
        self.assertIn("画外音不能驱动口型", str(ctx.exception))

    def test_lip_sync_for_the_on_screen_lead_passes(self):
        project = self._project(
            lip_sync=True, speaker="女主", narration="别弹了。你一弹，它们就会醒。"
        )
        self.assertIs(validate_project(project, "comic.json"), project)

    def test_lip_sync_on_a_shot_without_the_anchor_is_rejected(self):
        project = self._project(
            lip_sync=True, speaker="女主", narration="别弹了。", no_anchor=True
        )
        with self.assertRaises(ValueError) as ctx:
            validate_project(project, "comic.json")
        self.assertIn("no_anchor", str(ctx.exception))


class DeadAirLintTests(unittest.TestCase):
    def _project(self, duration, narration="这城压着它们，压了七十年。"):
        return {
            "title": "测试漫剧",
            "music": {"duration": 120, "lyrics": "[Instrumental]"},
            "shots": [_shot(
                1, duration, narration,
                "the girl raises her chin as the camera pushes in.",
            )],
        }

    def _lint(self, project, **kwargs):
        # 只观察 project.py 自己的空档判定，屏蔽 prompt_lint 的同词根提示
        kwargs.setdefault("prompt_lint", "off")
        buffer = io.StringIO()
        with contextlib.redirect_stdout(buffer):
            validate_project(project, "comic.json", **kwargs)
        return buffer.getvalue()

    def test_char_rate_estimate_reports_dead_air(self):
        self.assertIn("空档", self._lint(self._project(8.0)))

    def test_song_timing_only_replaces_estimates_for_matching_lyrics(self):
        project = self._project(8.0, "醒来吧")
        project.update(tts_enabled=False, music={"duration": 8, "lyrics": "[chorus]\n醒来吧"})
        self.assertNotIn("空档", self._lint(project))
        self.assertIn("实测配音", self._lint(project, voice_durations={1: 2.0}))
        project["tts_enabled"] = True
        self.assertIn("空档", self._lint(project))
        project["tts_enabled"] = False
        project["shots"][0]["narration"] = "旁白"
        self.assertIn("空档", self._lint(project))

    def test_measured_voice_replaces_the_estimate(self):
        report = self._lint(self._project(4.0), voice_durations={1: 3.2})
        self.assertNotIn("空档", report)

    def test_measured_voice_exposes_dead_air_the_estimate_missed(self):
        self.assertNotIn("空档", self._lint(self._project(4.0)))
        report = self._lint(self._project(4.0), voice_durations={1: 2.2})
        self.assertIn("台词（实测配音）2.2s", report)

    def test_voice_durations_of_a_missing_folder_are_empty(self):
        self.assertEqual(measure_voice_durations(None), {})
        self.assertEqual(measure_voice_durations(FIXTURES / "no_such_tts_dir"), {})


class SampleFixtureTests(unittest.TestCase):
    def test_mv_sample_is_valid_and_backward_compatible(self):
        path = FIXTURES / "project.sample.json"
        project = load_json_tolerant(path)
        self.assertIs(validate_project(project, str(path)), project)

    def test_comic_sample_is_valid(self):
        path = FIXTURES / "comic.sample.json"
        project = load_json_tolerant(path)
        self.assertIs(validate_project(project, str(path)), project)


class PromptLintWiringTests(unittest.TestCase):
    """core/prompts/lint 挂到 validate_project 入口后的三档行为。"""

    def _bad(self):
        project = _comic()
        project["shots"][0]["duration"] = 3.0  # 低于 H3 官方 4 秒下限
        return project

    def test_config_default_blocks_invalid_duration(self):
        project = self._bad()
        with self.assertRaisesRegex(ValueError, "h3_duration_out_of_range"):
            validate_project(project, "comic.json")

    def test_error_mode_blocks_before_gpu(self):
        project = self._bad()
        with self.assertRaises(ValueError) as ctx:
            validate_project(project, "comic.json", prompt_lint="error")
        self.assertIn("h3_duration_out_of_range", str(ctx.exception))

    def test_warn_mode_prints_and_passes(self):
        project = self._bad()
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertIs(validate_project(project, "comic.json", prompt_lint="warn"), project)
        self.assertIn("h3_duration_out_of_range", out.getvalue())

    def test_off_mode_is_silent(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            validate_project(self._bad(), "comic.json", prompt_lint="off")
        self.assertNotIn("h3_duration_out_of_range", out.getvalue())


if __name__ == "__main__":
    unittest.main()
