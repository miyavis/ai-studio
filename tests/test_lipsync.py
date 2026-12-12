"""Tests for the optional LongCat lip-sync stage."""
import json
import unittest
from pathlib import Path

from core import lipsync


PROJECT = (Path(__file__).resolve().parents[1] /
           "projects/comic/废墟星海钢琴曲/第1集/project.json")


class LipsyncConfigTests(unittest.TestCase):
  def test_frames_rule(self):
    for duration in (2.0, 4.5, 5.0, 6.2):
      frames = lipsync.frames_for(duration, 24)
      self.assertEqual((frames - 1) % 4, 0)
      self.assertGreaterEqual(frames, round(duration * 24))

  def test_known_frame_values(self):
    self.assertEqual(lipsync.frames_for(4.5, 24), 109)
    self.assertEqual(lipsync.frames_for(2.0, 24), 49)

  def test_config_defaults(self):
    self.assertTrue(lipsync.enabled())
    self.assertTrue(lipsync.fallback_enabled())
    self.assertEqual(lipsync.selected_ids({}), set())

  def test_selected_ids_from_project(self):
    project = {
      "lipsync": {"shot_ids": [15, 26]},
      "shots": [{"shot_id": 99, "lipsync": True}],
    }
    self.assertEqual(lipsync.selected_ids(project), {15, 26, 99})

  @unittest.skipUnless(PROJECT.exists(), "缺少本地 project fixture")
  def test_selected_ids_from_project_file(self):
    project = json.loads(PROJECT.read_text(encoding="utf-8-sig"))
    self.assertEqual(lipsync.selected_ids(project), {15, 26})

  def test_prompt_uses_longcat_nodes(self):
    prompt = lipsync.build_prompt("kf.png", "voice.wav", 109, 24, "test")
    types = {v["class_type"] for v in prompt.values()}
    self.assertIn("LongCatAvatarWhisperEmbeds", types)
    self.assertIn("WanVideoSamplerv2", types)
    self.assertNotIn("muse_talk_sampler", types)
    self.assertEqual(prompt["3"]["inputs"]["num_frames"], 113)
    self.assertEqual(prompt["7"]["inputs"]["num_frames"], 109)

  def test_prompt_derived_from_project(self):
    project = {
      "character_anchor": "a silver-haired swordsman in a black coat",
      "style_suffix": "anime cel shading, neon city",
      "negative_prompt": "blurry, watermark",
    }
    prompt = lipsync.build_prompt("kf.png", "voice.wav", 109, 24, "t", project)
    text = prompt["8"]["inputs"]
    self.assertIn("silver-haired swordsman", text["positive_prompt"])
    self.assertIn("anime cel shading", text["positive_prompt"])
    self.assertNotIn("cyan hair", text["positive_prompt"])
    self.assertEqual(text["negative_prompt"], "blurry, watermark")

  def test_prompt_override_and_defaults(self):
    override = {"lipsync": {"positive_prompt": "custom words"}}
    self.assertEqual(lipsync.positive_prompt(override), "custom words")
    self.assertEqual(lipsync.positive_prompt({}), lipsync.DEFAULT_POSITIVE)
    self.assertEqual(lipsync.negative_prompt({}), lipsync.DEFAULT_NEGATIVE)
    self.assertEqual(lipsync.negative_prompt({"negative_prompt": "x"}), "x")


if __name__ == "__main__":
  unittest.main()
