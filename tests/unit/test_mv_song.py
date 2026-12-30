"""Offline tests for MV song parameters: duration budget, structure markers, tag sanitising."""
import unittest

from ai_studio.core.project.schema import validate_project
from ai_studio.core.media.tags import sanitize_music_tags



class TagSanitisingTests(unittest.TestCase):
  def test_sanitised_tags(self):
    tags = sanitize_music_tags("pop, piano, 128 bpm, G major", has_lyrics=True, bpm=128, keyscale="G major")
    self.assertNotIn("bpm", tags.lower())
    self.assertNotIn("major", tags.lower())

class ProjectValidationTests(unittest.TestCase):
  def test_intro_and_outro_targets_must_be_positive(self):
    for key in ("intro_target", "outro_target"):
      with self.subTest(key=key):
        project = {
            "music": {"lyrics": "[Instrumental]", key: 0},
            "shots": [{"shot_id": 1, "duration": 5.0, "h3_motion_prompt": "pan"}],
        }
        with self.assertRaises(ValueError) as ctx:
          validate_project(project, "mv.json")
        self.assertIn(f"music.{key}", str(ctx.exception))


if __name__ == "__main__":
  unittest.main()
