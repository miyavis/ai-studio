"""GPU 前提示词/参数拦截规则测试。

RED 基线来自 2026-12-13 的四模型官方口径核对（取证表已并入 docs/SKILL.md
阶段三「0. 四模型官方口径骨架」）：真实 project.json 里已经存在
「H3 区间时间写法」「镜长低于官方 4 秒下限」「style_suffix 带比例与画质堆叠词」
「数字年龄」等一批违规项。这里用最小合成样本逐条锁住规则本身。
"""
import json
import pathlib
import unittest

from ai_studio.core.prompts.lint import (
    SPEAKER_NATIVE_LANGUAGE,
    lint_project,
    lint_workflow,
    rules_covered,
    speaker_native_language,
)


def shot(sid, **kw):
    base = {
        "shot_id": sid,
        "duration": 5.0,
        "keyframe_t2i_prompt": "The image is a vertical cinematic 3D render of a young "
        "adult woman mechanic. " * 5,
        "h3_motion_prompt": "At 00:00.000, she lifts her wrench; the camera trucks left.",
    }
    base.update(kw)
    return base


def project(**kw):
    base = {
        "title": "测试漫剧",
        "onscreen_speaker": "女主",
        "style_suffix": "cinematic anime look, shallow depth of field",
        "negative_prompt": "",
        "music": {"duration": 120, "lyrics": "[Instrumental]", "tags": "cinematic piano score"},
        "shots": [shot(1), shot(2)],
    }
    base.update(kw)
    return base


def ids(findings, level=None):
    return [f.rule for f in findings if level is None or f.level == level]


class CoverageTests(unittest.TestCase):
    def test_all_twenty_rules_are_registered(self):
        self.assertGreaterEqual(len(rules_covered()), 20)


class FormatGateTests(unittest.TestCase):
    def test_clean_project_has_no_errors(self):
        self.assertEqual([f for f in lint_project(project()) if f.level == "error"], [])

    def test_h3_range_notation_is_rejected(self):
        # 官方：Use a single timestamp (`At 00:05.000`), not a range like `[5s-8s]`
        p = project(shots=[shot(1, h3_motion_prompt="[0s-2s] she turns her head. [2s-5s] camera pushes in.")])
        self.assertIn("h3_range_notation", ids(lint_project(p)))

    def test_h3_from_to_range_is_rejected(self):
        p = project(shots=[shot(1, h3_motion_prompt="From 00:00.000 to 00:02.000, she turns her head.")])
        self.assertIn("h3_range_notation", ids(lint_project(p)))

    def test_h3_negative_list_is_rejected(self):
        p = project(shots=[shot(1, h3_motion_prompt="She walks forward, no text, no watermark, no dialogue.")])
        hits = ids(lint_project(p))
        self.assertIn("h3_negative_directive", hits)

    def test_narration_ellipsis_warns(self):
        p = project(shots=[shot(1, narration="她还活着……不，那已经不是她了。")])
        self.assertIn("tts_ellipsis_in_line", ids(lint_project(p), "warn"))

    def test_aspect_ratio_in_prompt_is_rejected(self):
        p = project(shots=[shot(1, keyframe_t2i_prompt="A woman in a ruined hall, vertical 9:16 composition, 4k.")])
        self.assertIn("t2i_ratio_or_resolution", ids(lint_project(p)))

    def test_quality_boosters_are_rejected(self):
        p = project(shots=[shot(1, keyframe_t2i_prompt="A woman, Unreal Engine 5, Octane render, masterpiece.")])
        self.assertIn("t2i_quality_booster", ids(lint_project(p)))

    def test_numeric_age_is_rejected(self):
        p = project(shots=[shot(1, keyframe_t2i_prompt="A 26-year-old woman mechanic at the window.")])
        self.assertIn("t2i_numeric_age", ids(lint_project(p)))

    def test_style_and_negative_contradiction_is_rejected(self):
        # 官方：H3/Qwen 负面清单会反向引入概念；两边互相打架必须拦住
        p = project(
            style_suffix="photorealistic 3D render, detailed skin texture",
            negative_prompt="3d render, photorealistic, low quality",
        )
        self.assertIn("t2i_style_negative_conflict", ids(lint_project(p)))

    def test_thin_prompts_warn(self):
        p = project(shots=[shot(1, keyframe_t2i_prompt="A woman in a hall.", h3_motion_prompt="She turns.")])
        warnings = ids(lint_project(p), "warn")
        self.assertIn("t2i_thin_prompt", warnings)
        self.assertIn("h3_thin_prompt", warnings)


class ParameterGateTests(unittest.TestCase):
    def test_shot_below_official_h3_minimum_is_rejected(self):
        p = project(shots=[shot(1, duration=3.0)])
        self.assertIn("h3_duration_out_of_range", ids(lint_project(p)))

    def test_director_short_cut_is_distinct_from_the_generation_limit(self):
        production = {"enabled": True, "kind": "comic", "director": {
            "schema_version": 1, "phase": "stills", "video_workflow": "pika-dialogue-take"}}
        for seconds in (1.5, 3):
            p = project(shots=[shot(1, duration=seconds)], production=production)
            self.assertNotIn("h3_duration_out_of_range", ids(lint_project(p)))
        for seconds in (1.49, 15.1):
            p = project(shots=[shot(1, duration=seconds)], production=production)
            self.assertIn("h3_duration_out_of_range", ids(lint_project(p)))

    def test_director_short_music_slice_is_only_partial_pika_reference(self):
        from ai_studio.core.prompts.h3.pika_intent import pika_planned_relations
        p = project(shots=[shot(1, duration=39 / 24), shot(2, duration=5)])
        self.assertEqual(pika_planned_relations(p, "mv")[1], "fully_copy")
        p["production"] = {"enabled": True, "kind": "mv", "director": {
            "schema_version": 1, "phase": "stills", "video_workflow": "pika-dialogue-take"}}
        self.assertEqual(pika_planned_relations(p, "mv")[1], "partially_copy")
        # 36.4 + 107.4 rounds to 144. The second slot uses 108 frames, not 107.
        p["shots"] = [shot(1, duration=36.4 / 24), shot(2, duration=107.4 / 24)]
        self.assertEqual(pika_planned_relations(p, "mv")[2], "partially_copy")

    def test_shot_above_official_h3_maximum_is_rejected(self):
        p = project(shots=[shot(1, duration=16.0)])
        self.assertIn("h3_duration_out_of_range", ids(lint_project(p)))

    def test_speaker_native_language_mismatch_is_rejected(self):
        p = project(shots=[shot(1, speaker="女主", narration="第七天，城里最后的人要拆了她。")])
        findings = lint_project(p, voice_presets={"女主": "Aiden"}, language="Chinese")
        self.assertIn("tts_speaker_language_mismatch", ids(findings))

    def test_alias_speaker_is_normalized_before_the_preset_lookup(self):
        # 第1集写的是「女机械师」，渲染时归一成「女主」；lint 必须跟着归一
        p = project(shots=[shot(1, speaker="女机械师", narration="第七天，城里最后的人要拆了她。")])
        findings = lint_project(p, voice_presets={"女主": "Aiden"}, language="Chinese")
        self.assertIn("tts_speaker_language_mismatch", ids(findings))

    def test_native_speaker_passes(self):
        p = project(shots=[shot(1, speaker="女主", narration="第七天，城里最后的人要拆了她。")])
        findings = lint_project(p, voice_presets={"女主": "Serena"}, language="Chinese")
        self.assertNotIn("tts_speaker_language_mismatch", ids(findings))

    def test_official_native_language_table(self):
        self.assertEqual(speaker_native_language("Uncle_Fu"), "Chinese")
        self.assertEqual(speaker_native_language("Ono_Anna"), "Japanese")
        self.assertEqual(speaker_native_language("Sohee"), "Korean")
        self.assertTrue(speaker_native_language("Dylan").startswith("Chinese"))

    def test_slow_speech_instruct_conflicts_with_shot_length(self):
        p = project(shots=[shot(1, duration=4.0, speaker="女主",
                                narration="第七天，城里最后的人要拆了她。",
                                emotion="压低声音，带着警告，语速很慢")])
        self.assertIn("tts_rate_conflicts_with_duration", ids(lint_project(p)))

    def test_line_too_long_for_shot_is_rejected(self):
        p = project(shots=[shot(1, duration=4.0, speaker="女主",
                                narration="这是一句明显超出镜头时长的长台词要占掉十几秒才能念完根本塞不进四秒的镜头里")])
        self.assertIn("tts_line_overruns_shot", ids(lint_project(p)))

    def test_bgm_seed_pinned_in_project_clears_the_warning(self):
        # run_comic/run_mv 现在会把 music.seed 透传给 ACE-Step，规则要认这个声明
        p = project(music={"duration": 120, "lyrics": "[Instrumental]",
                          "tags": "cinematic orchestral score", "seed": 20261213})
        self.assertNotIn("ace_seed_randomized", ids(lint_project(p), "warn"))

    def test_instrumental_tags_conflict_warns(self):
        p = project(music={
            "duration": 120,
            "lyrics": "[Instrumental]",
            "tags": "cinematic score, no vocals, instrumental",
        })
        self.assertIn("ace_instrumental_negative_tags", ids(lint_project(p), "warn"))

    def test_caption_over_official_char_limit(self):
        p = project(music={"duration": 120, "lyrics": "[Instrumental]", "tags": "a" * 600})
        self.assertIn("ace_caption_too_long", ids(lint_project(p)))


class WorkflowGateTests(unittest.TestCase):
    def test_t2i_steps_below_official_range_warns(self):
        wf = {"1": {"class_type": "KSampler", "inputs": {"steps": 25, "cfg": 2.0}}}
        self.assertIn("t2i_steps_low", ids(lint_workflow(wf, "t2i")))

    def test_negative_prompt_ignored_at_cfg_one(self):
        wf = {"1": {"class_type": "KSampler", "inputs": {"steps": 40, "cfg": 1.0}}}
        self.assertIn("t2i_negative_ignored", ids(lint_workflow(wf, "t2i", negative_prompt="blurry")))

    def test_h3_canvas_must_be_multiple_of_32(self):
        wf = {"9": {"class_type": "MiniMaxH3Director", "inputs": {"width": 480, "height": 863}}}
        self.assertIn("h3_canvas_not_multiple_of_32", ids(lint_workflow(wf, "h3")))

    def test_h3_canvas_must_match_previous_render(self):
        wf = {"9": {"class_type": "MiniMaxH3Director", "inputs": {"width": 864, "height": 480}}}
        findings = lint_workflow(wf, "h3", prev_canvas=(480, 864))
        self.assertIn("h3_canvas_changed", ids(findings))

    def test_h3_global_prompt_rejects_negative_and_ratio(self):
        wf = {"9": {"class_type": "MiniMaxH3Director",
                    "inputs": {"width": 480, "height": 864,
                               "global_prompt": "cinematic anime 9:16, no text, no watermark"}}}
        found = ids(lint_workflow(wf, "h3"))
        self.assertIn("h3_negative_directive", found)
        self.assertIn("h3_canvas_ratio_written_in", found)

    def test_h3_scheduler_params_match_official_pi_h3_1_5(self):
        wf = {"8": {"class_type": "pi-Flow Scheduler",
                    "inputs": {"max_raw_t": 0.7, "final_step_size_scale": 1.0}}}
        self.assertIn("h3_scheduler_off_official", ids(lint_workflow(wf, "h3")))

    def test_acestep_language_should_be_unknown_for_instrumental(self):
        wf = {"94": {"class_type": "TextEncodeAceStepAudio1.5",
                     "inputs": {"language": "zh", "lyrics": "[Instrumental]"}}}
        self.assertIn("ace_language_set_for_instrumental", ids(lint_workflow(wf, "acestep")))

    def test_bgm_seed_not_fixed_warns(self):
        wf = {"94": {"class_type": "TextEncodeAceStepAudio1.5", "inputs": {"language": "unknown"}}}
        self.assertIn("ace_seed_randomized", ids(lint_workflow(wf, "acestep", bgm_seed=None)))

    def test_bgm_seed_fixed_passes(self):
        wf = {"94": {"class_type": "TextEncodeAceStepAudio1.5", "inputs": {"language": "unknown"}}}
        self.assertNotIn("ace_seed_randomized", ids(lint_workflow(wf, "acestep", bgm_seed=20261213)))

    def test_ref2va_reference_file_limit(self):
        wf = {"9": {"class_type": "MiniMaxH3Director",
                    "inputs": {"width": 480, "height": 864, "images": ["x"] * 10}}}
        self.assertIn("h3_ref_limit_exceeded", ids(lint_workflow(wf, "h3")))


class EnforceTests(unittest.TestCase):
    def test_enforce_raises_on_errors(self):
        from ai_studio.core.prompts.lint import enforce, findings_text

        findings = lint_project(project(shots=[shot(1, duration=3.0)]))
        with self.assertRaises(ValueError) as ctx:
            enforce(findings, source="project.json")
        self.assertIn("h3_duration_out_of_range", str(ctx.exception))
        self.assertIn("h3_duration_out_of_range", findings_text(findings))

    def test_enforce_warn_mode_does_not_raise(self):
        from ai_studio.core.prompts.lint import enforce

        findings = lint_project(project(shots=[shot(1, duration=3.0)]))
        enforce(findings, mode="warn", source="project.json")

    def test_enforce_off_is_silent(self):
        from ai_studio.core.prompts.lint import enforce

        enforce(lint_project(project(shots=[shot(1, duration=3.0)])), mode="off")


class FixtureShapeTests(unittest.TestCase):
    """按新模板重写的 sample 工程必须零 error（warn 允许：提示词厚度另有决策）。"""

    def test_comic_sample_is_official_shape(self):
        project = json.loads(
            (pathlib.Path(__file__).parents[1] / "fixtures" / "comic.sample.json").read_text("utf-8")
        )
        errors = [f for f in lint_project(project, language="Chinese") if f.level == "error"]
        self.assertEqual([], [f.rule for f in errors])

    def test_mv_sample_is_official_shape(self):
        project = json.loads(
            (pathlib.Path(__file__).parents[1] / "fixtures" / "project.sample.json").read_text("utf-8")
        )
        errors = [f for f in lint_project(project, language="Chinese") if f.level == "error"]
        self.assertEqual([], [f.rule for f in errors])

    def test_chinese_dialogue_only_uses_native_speakers(self):
        # SKILL 0.3 的口径：language=Chinese 时只能用中文原生声线
        native = [s for s, lang in SPEAKER_NATIVE_LANGUAGE.items() if lang.startswith("Chinese")]
        self.assertEqual(sorted(["Vivian", "Serena", "Uncle_Fu", "Dylan", "Eric"]), sorted(native))


    def test_hand_written_shot_label_warns(self):
        # 脚本会自动补 [Shot 1] 与首行引用句；手写标签会双重标注。
        # 一镜到底里塞 At 00:0X.000 也属误用（官方把时间戳留给切镜点）。
        p = project(shots=[shot(1, h3_motion_prompt="[Shot 1] she lifts the wrench. At 00:03.000, she turns.")])
        self.assertIn("h3_shot_label_written_in", ids(lint_project(p), "warn"))

    def test_clean_prose_has_no_shot_label_warning(self):
        p = project(shots=[shot(1, h3_motion_prompt=(
            "She lifts the wrench, knuckles whitening; the camera trucks left at slow speed. "
            "Then she turns toward the hangar mouth and the camera pushes in at fast speed."
        ))])
        self.assertNotIn("h3_shot_label_written_in", ids(lint_project(p)))


class CliReportTests(unittest.TestCase):
    """手动命令 `python -m ai_studio.core.prompts.lint` 要把 music.seed 认下来。"""

    def _report(self, music, tmp):
        from ai_studio.core.prompts.lint import main

        proj_path = pathlib.Path(tmp) / "project.json"
        proj_path.write_text(
            json.dumps({"title": "t", "music": music, "shots": []}, ensure_ascii=False), "utf-8"
        )
        out = pathlib.Path(tmp) / "lint.txt"
        wf = pathlib.Path(__file__).resolve().parents[2] / "workflows" / "audio" / "acestep_api.json"
        main([str(proj_path), "--workflows", f"acestep={wf}", "--mode", "off", "--out", str(out)])
        return out.read_text("utf-8")

    def test_pinned_seed_clears_cli_warning(self):
        import tempfile

        music = {"duration": 120, "lyrics": "[Instrumental]", "tags": "cinematic score", "seed": 20261213}
        with tempfile.TemporaryDirectory() as tmp:
            self.assertNotIn("ace_seed_randomized", self._report(music, tmp))

    def test_missing_seed_still_warns_in_cli(self):
        import tempfile

        music = {"duration": 120, "lyrics": "[Instrumental]", "tags": "cinematic score"}
        with tempfile.TemporaryDirectory() as tmp:
            self.assertIn("ace_seed_randomized", self._report(music, tmp))


if __name__ == "__main__":
    unittest.main()
