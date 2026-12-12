"""Offline tests for the official MiniMax H3 I2VA prompt wrapper."""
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
        out = hp.build_i2va_prompt("[0s-2s] lantern sways. [2s-5s] camera slowly pushes down the street.")
        self.assertIn(
            "integrated_multimodal_description: [Shot 1] From 00:00.000 to 00:02.000, lantern sways. "
            "From 00:02.000 to 00:05.000, camera slowly pushes down the street.",
            out,
        )

    def test_plain_prompt_is_kept_verbatim(self):
        out = hp.build_i2va_prompt("镜头缓慢推进，人物抬头")
        self.assertIn("integrated_multimodal_description: [Shot 1] 镜头缓慢推进，人物抬头", out)

    def test_soundscape_and_music_can_be_overridden(self):
        out = hp.build_i2va_prompt("pan", soundscape="Rain on stone.", music="Sparse piano.")
        self.assertIn("overall_soundscape: Rain on stone.", out)
        self.assertIn("non_diegetic_music: Sparse piano.", out)

    def test_default_soundscape_forbids_speech_and_music(self):
        out = hp.build_i2va_prompt("pan")
        self.assertIn("no dialogue", out)
        self.assertIn("non_diegetic_music: N/A", out)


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
        self.assertIn("平静里带一点恨意", out)
        self.assertLess(out.index("retention_analysis:"), out.index("detailed_description:"))

    def test_no_narration_has_no_dialogue_tag(self):
        out = hp.build_r2va_prompt("pan", narration="")
        self.assertNotIn("<d>", out)


class MarkerTests(unittest.TestCase):
    def test_max_marker_end(self):
        self.assertEqual(hp.max_time_marker("[0s-2s] a. [2s-5.5s] b."), 5.5)

    def test_no_marker_returns_zero(self):
        self.assertEqual(hp.max_time_marker("camera pushes in"), 0.0)


if __name__ == "__main__":
    unittest.main()
