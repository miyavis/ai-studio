"""Offline tests for the official MiniMax H3 prompt builders."""
import unittest

from core import h3_prompt as hp


class BuildPromptTests(unittest.TestCase):
    def test_first_line_is_the_i2va_alignment_instruction(self):
        out = hp.build_i2va_prompt("lantern sways.")
        self.assertTrue(
            out.startswith(
                "For the target video, at 0.00 seconds into the target video, "
                "<Picture 1> (from [Shot 1]) is fully referenced.\n\n"
            )
        )

    def test_three_core_fields_in_official_order(self):
        out = hp.build_i2va_prompt("lantern sways.")
        imd = out.index("integrated_multimodal_description:")
        snd = out.index("overall_soundscape:")
        mus = out.index("non_diegetic_music:")
        self.assertLess(imd, snd)
        self.assertLess(snd, mus)

    def test_time_markers_become_official_timeline_notation(self):
        # 官方 base-en.txt §4.2：At 00:0X.000 只标切镜点，首镜不写时间戳。
        # 一镜到底的素材不能伪造 From-to 区间（官方明确禁止区间写法）。
        out = hp.build_i2va_prompt("[0s-2s] lantern sways. [2s-5s] camera slowly pushes down the street.")
        self.assertIn(
            "integrated_multimodal_description: [Shot 1] lantern sways, "
            "then camera slowly pushes down the street.",
            out,
        )
        self.assertNotIn("From 00:0", out)
        self.assertNotIn("[0s-2s]", out)

    def test_plain_prompt_is_kept_verbatim(self):
        out = hp.build_i2va_prompt("镜头缓慢推进，人物抬头")
        self.assertIn("integrated_multimodal_description: [Shot 1] 镜头缓慢推进，人物抬头", out)

    def test_soundscape_and_music_can_be_overridden(self):
        out = hp.build_i2va_prompt("pan", soundscape="Rain on stone.", music="Sparse piano.")
        self.assertIn("overall_soundscape: Rain on stone.", out)
        self.assertIn("non_diegetic_music: Sparse piano.", out)

    def test_default_soundscape_has_no_negative_directives(self):
        # 官方 §4.6：soundscape 正面描述听得见的声音；对白本就不该出现在这里，
        # 写 "no dialogue" 反而把「对话」这个概念喂给模型。
        out = hp.build_i2va_prompt("pan")
        soundscape = out.split("overall_soundscape: ", 1)[1].split("non_diegetic_music:", 1)[0]
        self.assertNotIn("no dialogue", soundscape.lower())
        self.assertNotIn("no singing", soundscape.lower())
        self.assertNotIn("no narration", soundscape.lower())
        self.assertRegex(soundscape.strip(), r"^[A-Z].*\.$")

    def test_default_soundscape_is_one_to_four_sentences(self):
        sentences = [s for s in hp.DEFAULT_SOUNDSCAPE.split(".") if s.strip()]
        self.assertLessEqual(len(sentences), 4)

    def test_style_and_opening_composition_lead_the_shot(self):
        out = hp.build_i2va_prompt(
            "she raises her chin.",
            style="photorealistic 3D render, cinematic",
            subject="a cyan-haired woman in a white dress",
            composition="front-facing medium close-up of the girl at the piano",
        )
        body = out.split("integrated_multimodal_description: [Shot 1] ", 1)[1]
        # _adapt_style_for_h3() strips abstract T2I adjectives (photorealistic,
        # cinematic) per official H3 guidance, leaving only "3D render".
        self.assertTrue(body.startswith("3D render."))
        self.assertNotIn("photorealistic", body)
        self.assertNotIn("cinematic", body)
        self.assertIn("The shot opens on front-facing medium close-up", body)
        self.assertIn("keeps the same face, hair, outfit and proportions", body)


class CameraVocabularyTests(unittest.TestCase):
    def test_free_form_wording_is_rewritten_to_official_terms(self):
        out = hp.normalize_camera_terms(
            "the camera cranes down and then snaps into a fast lateral dolly right"
        )
        self.assertIn("pedestal down", out)
        self.assertIn("truck right", out)
        self.assertNotIn("crane", out)
        self.assertNotIn("dolly", out)

    def test_dolly_zoom_becomes_push_in_with_zoom_out(self):
        out = hp.normalize_camera_terms("a slow dolly zoom (vertigo effect)")
        self.assertIn("push in while zooming out", out)

    def test_whip_pan_becomes_fast_pan(self):
        self.assertIn("pan right at fast speed", hp.normalize_camera_terms("a whip pan right"))

    def test_official_terms_are_detected(self):
        self.assertTrue(hp.has_camera_motion("the camera trucks left at slow speed"))
        self.assertTrue(hp.has_camera_motion("the camera arcs around her"))
        self.assertFalse(hp.has_camera_motion("she raises her chin and looks up"))

    def test_locked_off_boilerplate_is_detected(self):
        self.assertTrue(
            hp.locked_off_phrases(
                "The camera stays locked off at the same framing and lens as the first frame"
            )
        )
        self.assertTrue(hp.locked_off_phrases("the movement settles back into stillness before the cut"))
        self.assertFalse(hp.locked_off_phrases("the camera pushes in at fast speed"))


class R2VAPromptTests(unittest.TestCase):
    def test_official_ref2va_structure(self):
        out = hp.build_r2va_prompt(
            "[0s-4s] she plays the piano.",
            project={"character_anchor": "cyan-haired woman", "style_suffix": "realistic 3D"},
            narration="这城压着它们，压了七十年。",
            emotion="平静里带一点恨意",
        )
        for field in ("subject_definitions:", "summary:", "retention_analysis:",
                      "detailed_description:", "overall_soundscape:", "non_diegetic_music:"):
            self.assertIn(field, out)
        self.assertIn("<Picture 1>", out)
        self.assertIn("<Audio 1>", out)
        self.assertIn("<d>[Chinese] 这城压着它们，压了七十年。</d>", out)
        # Chinese emotion feeds local Qwen3-TTS only; H3 body accepts English
        # delivery cues only (_emotion_clause skips CJK text).
        self.assertNotIn("平静里带一点恨意", out)
        en = hp.build_r2va_prompt(
            "[0s-4s] she plays the piano.",
            project={"character_anchor": "cyan-haired woman"},
            narration="hello",
            emotion="calm with a trace of resentment",
        )
        self.assertIn("calm with a trace of resentment", en)
        self.assertLess(out.index("retention_analysis:"), out.index("detailed_description:"))
        self.assertEqual(out.count("detailed_description:"), 1)

    def test_no_narration_has_no_dialogue_tag(self):
        out = hp.build_r2va_prompt("pan", narration="")
        self.assertNotIn("<d>", out)

    def test_on_screen_dialogue_drives_the_lips(self):
        out = hp.build_r2va_prompt(
            "[0s-4s] she lifts her chin.",
            project={"character_anchor": "a cyan-haired woman"},
            narration="我来按。",
            speaker="女主",
            onscreen_speaker="女主",
        )
        self.assertIn("<Subject 1> (S1) says", out)
        self.assertIn("lips move precisely with every syllable of <Audio 1>", out)
        self.assertNotIn("off-screen voiceover", out)

    def test_off_screen_voice_uses_the_official_voiceover_phrase(self):
        out = hp.build_r2va_prompt(
            "[0s-4s] ash sweeps the avenue.",
            project={"character_anchor": "a cyan-haired woman"},
            narration="别弹了。",
            speaker="旁白",
            onscreen_speaker="女主",
            subject_visible=True,
        )
        self.assertIn("says in an off-screen voiceover:", out)
        self.assertIn("lips remain completely closed", out)
        self.assertNotIn("lips move precisely", out)

    def test_subject_is_not_claimed_when_it_is_not_on_screen(self):
        out = hp.build_r2va_prompt(
            "[0s-4s] ash sweeps the avenue.",
            project={"character_anchor": "a cyan-haired woman"},
            narration="别弹了。",
            speaker="旁白",
            onscreen_speaker="女主",
            subject_visible=False,
        )
        self.assertNotIn("<Subject 1>", out)
        self.assertIn("does not belong to anyone visible", out)

    def test_picture_is_defined_as_the_first_frame(self):
        out = hp.build_r2va_prompt(
            "[0s-4s] she plays the piano.",
            project={"character_anchor": "a cyan-haired woman"},
            composition="front-facing medium close-up of the girl at the piano",
        )
        self.assertIn(
            "<Picture 1> is the first frame of [Shot 1], showing front-facing medium close-up",
            out,
        )
        self.assertIn("<Picture 1> ([Shot 1] first frame): fully_preserved", out)

    def test_summary_uses_the_keyframe_completion_task_type(self):
        out = hp.build_r2va_prompt(
            "[0s-4s] she plays the piano.",
            project={"character_anchor": "a cyan-haired woman"},
        )
        self.assertTrue(out.split("summary:\n", 1)[1].startswith("[keyframe completion"))

    def test_speech_ban_is_dropped_from_the_soundscape_when_the_shot_has_a_line(self):
        out = hp.build_r2va_prompt(
            "[0s-4s] she plays the piano.",
            project={"character_anchor": "a cyan-haired woman"},
            narration="我来按。",
            soundscape="Cold wind over concrete ruins, no dialogue, no narration, no singing.",
        )
        soundscape = out.split("overall_soundscape:", 1)[1]
        self.assertIn("Cold wind over concrete ruins", soundscape)
        self.assertNotIn("no dialogue", soundscape)


class OnscreenSpeakerTests(unittest.TestCase):
    def test_female_anchor_maps_to_the_female_lead(self):
        self.assertEqual(hp.infer_onscreen_speaker("a slender young woman with cyan hair"), "女主")

    def test_male_anchor_maps_to_the_male_lead(self):
        self.assertEqual(hp.infer_onscreen_speaker("a young swordsman in dark blue armor"), "男主")


class VoiceModeTests(unittest.TestCase):
    _project = {"character_anchor": "a cyan-haired woman", "onscreen_speaker": "女主"}

    def test_on_screen_lead_speaking_routes_to_r2v(self):
        mode, onscreen, visible = hp.resolve_voice_mode(
            self._project, {"speaker": "女主", "narration": "我来按。"}
        )
        self.assertEqual(mode, "r2v")
        self.assertEqual(onscreen, "女主")
        self.assertTrue(visible)

    def test_voice_over_routes_to_i2v(self):
        mode, _, _ = hp.resolve_voice_mode(
            self._project, {"speaker": "旁白", "narration": "这座城已经死了七十年。"}
        )
        self.assertEqual(mode, "i2v")

    def test_shot_without_the_anchor_routes_to_i2v(self):
        mode, _, visible = hp.resolve_voice_mode(
            self._project, {"speaker": "女主", "narration": "我来按。", "no_anchor": True}
        )
        self.assertEqual(mode, "i2v")
        self.assertFalse(visible)

    def test_shot_without_a_line_routes_to_i2v(self):
        mode, _, _ = hp.resolve_voice_mode(self._project, {"speaker": "女主"})
        self.assertEqual(mode, "i2v")

    def test_explicit_lip_sync_overrides_the_speaker_rule(self):
        mode, _, _ = hp.resolve_voice_mode(
            self._project, {"speaker": "旁白", "narration": "别弹了。", "lip_sync": True}
        )
        self.assertEqual(mode, "r2v")

    def test_explicit_lip_sync_false_keeps_the_shot_off_r2v(self):
        mode, _, _ = hp.resolve_voice_mode(
            self._project, {"speaker": "女主", "narration": "我来按。", "lip_sync": False}
        )
        self.assertEqual(mode, "i2v")


class MarkerTests(unittest.TestCase):
    def test_max_marker_end(self):
        self.assertEqual(hp.max_time_marker("[0s-2s] a. [2s-5.5s] b."), 5.5)

    def test_no_marker_returns_zero(self):
        self.assertEqual(hp.max_time_marker("camera pushes in"), 0.0)


if __name__ == "__main__":
    unittest.main()
