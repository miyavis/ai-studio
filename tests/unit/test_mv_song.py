"""Offline tests for MV song parameters and duration budget."""
import unittest

from ai_studio.core.project.schema import validate_project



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
