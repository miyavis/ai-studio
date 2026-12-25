"""Regression coverage for the prompt packages' entry points and rule order."""
import unittest

from ai_studio.core.prompts.lint import lint_project


class PromptModuleTests(unittest.TestCase):
    def test_project_checks_keep_output_order(self):
        project = {
            "style_suffix": "wide 16:9",
            "shots": [{"shot_id": 1, "duration": 2,
                       "h3_motion_prompt": "a slow zoom then turns then stops",
                       "keyframe_t2i_prompt": "A bridge in 16:9", "narration": "测试…"}],
            "music": {"lyrics": "[Instrumental]", "tags": "no vocals"},
        }
        self.assertEqual([f.rule for f in lint_project(project, video_mode="i2va")], [
            "t2i_ratio_or_resolution", "h3_motion_overloaded", "tts_ellipsis_in_line",
            "t2i_ratio_or_resolution", "t2i_thin_prompt", "h3_thin_prompt",
            "h3_duration_out_of_range", "ace_instrumental_negative_tags", "ace_seed_randomized",
        ])

    def test_prompt_packages_expose_the_current_entry_points(self):
        from ai_studio.core.prompts.h3 import build_pika_ref2va_prompt
        from ai_studio.core.prompts.h3.pika import build_pika_ref2va_prompt as pika
        from ai_studio.core.prompts.lint.project import lint_project as project
        self.assertIs(build_pika_ref2va_prompt, pika)
        self.assertIs(lint_project, project)
