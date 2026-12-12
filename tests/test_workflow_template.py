"""Tests for declarative stage numbering and workflow parameter templates."""
import unittest

import run_comic
import run_mv
from core.pipeline import stage_banner
from core.workflow_template import (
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
    self.assertIn("[阶段 7/7]", banner)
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


if __name__ == "__main__":
  unittest.main()
