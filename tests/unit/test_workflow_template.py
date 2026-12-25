"""Tests for declarative stage numbering and workflow parameter templates."""
import unittest

from tests.fixtures import legacy_comic as run_comic
from tests.fixtures import legacy_mv as run_mv
from ai_studio.core.project.pipeline import stage_banner
from ai_studio.core.comfy.runner.audio import _apply_acestep_params
from ai_studio.core.comfy.template import (
    ROLE_RULES,
    find_nodes,
    matches,
    set_param,
    set_params,
)


class StageBannerTests(unittest.TestCase):
  def test_comic_stage_numbers_match_declaration(self):
    banner = stage_banner(
        run_comic.COMIC_STAGES, "混音与成片合成", "音画对齐 + 混音 + 硬字幕烧录成片"
    )
    self.assertIn("[阶段 6/6]", banner)
    self.assertIn("音画对齐", banner)

  def test_mv_stage_numbers_match_declaration(self):
    banner = stage_banner(run_mv.MV_STAGES, "字幕与成片合成", "逐段重编码 + 合成 MV 成片")
    self.assertIn("[阶段 6/6]", banner)

  def test_unknown_stage_is_rejected(self):
    with self.assertRaises(ValueError):
      stage_banner(run_mv.MV_STAGES, "不存在的阶段")


class WorkflowTemplateTests(unittest.TestCase):
  def test_director_role_excludes_refine(self):
    director = {"class_type": "MiniMaxH3Director"}
    refine = {"class_type": "MiniMaxH3DirectorRefine"}
    self.assertTrue(matches(director, "director"))
    self.assertFalse(matches(refine, "director"))
    self.assertTrue(matches(refine, "director_refine"))

  def test_find_nodes_returns_ids(self):
    wf = {
        "1": {"class_type": "MiniMaxH3Director", "inputs": {}},
        "2": {"class_type": "MiniMaxH3DirectorRefine", "inputs": {}},
        "3": {"class_type": "SaveVideo", "inputs": {"filename_prefix": "old"}},
    }
    self.assertEqual([k for k, _ in find_nodes(wf, "director")], ["1"])
    self.assertEqual([k for k, _ in find_nodes(wf, "save")], ["3"])

  def test_set_param_writes_alias_key(self):
    node = {"class_type": "MiniMaxH3Director", "inputs": {"global_prompt": "old"}}
    self.assertTrue(set_params(node, "prompt", "new"))
    self.assertEqual(node["inputs"]["global_prompt"], "new")
    self.assertFalse(set_param(node, "lyrics", "x"))

  def test_role_rules_can_be_extended_without_touching_callers(self):
    ROLE_RULES["custom_role"] = {"exact": (), "contains": ("FutureTextNode",)}
    try:
      node = {"class_type": "FutureTextNodeV2", "inputs": {"prompt": "old"}}
      self.assertTrue(matches(node, "custom_role"))
      self.assertTrue(set_param(node, "prompt", "new"))
      self.assertEqual(node["inputs"]["prompt"], "new")
    finally:
      ROLE_RULES.pop("custom_role", None)


class AceStepParamTests(unittest.TestCase):
  """器乐轨的 language 开关与可复现 seed（ACE-Step 1.5 官方口径）。"""

  def _wf(self):
    return {
        "94": {"class_type": "TextEncodeAceStepAudio1.5",
               "inputs": {"language": "zh", "tags": "", "lyrics": "", "duration": 0}},
        "8": {"class_type": "KSampler", "inputs": {"seed": 0, "steps": 8}},
    }

  def test_instrumental_track_switches_language_to_unknown(self):
    wf = self._wf()
    _apply_acestep_params(wf, tags="cinematic orchestral score", lyrics="[Instrumental]", duration=120)
    self.assertEqual(wf["94"]["inputs"]["language"], "unknown")

  def test_vocal_track_keeps_the_template_language(self):
    wf = self._wf()
    _apply_acestep_params(wf, tags="pop", lyrics="[verse]\n一句歌词", duration=90)
    self.assertEqual(wf["94"]["inputs"]["language"], "zh")

  def test_empty_lyrics_count_as_instrumental(self):
    # run_mv 的歌词被剔空时走的就是这条路，同样要按器乐口径处理
    wf = self._wf()
    _apply_acestep_params(wf, tags="pop", lyrics="", duration=90)
    self.assertEqual(wf["94"]["inputs"]["language"], "unknown")

  def test_explicit_seed_is_reused_for_every_sampler(self):
    wf = self._wf()
    _apply_acestep_params(wf, tags="pop", lyrics="[verse]\n词", duration=90, seed=20261213)
    self.assertEqual(wf["8"]["inputs"]["seed"], 20261213)

  def test_seed_is_reported_when_not_fixed(self):
    wf = self._wf()
    seed = _apply_acestep_params(wf, tags="pop", lyrics="[verse]\n词", duration=90)
    self.assertEqual(wf["8"]["inputs"]["seed"], seed)
    self.assertGreater(seed, 0)


if __name__ == "__main__":
  unittest.main()
