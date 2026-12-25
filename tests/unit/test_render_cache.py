"""Offline tests for content-fingerprint based resume."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from ai_studio.core.comfy import client as comfy
from ai_studio.core.comfy import client as cc
from ai_studio.core.comfy import runner as wr
from ai_studio.core.cache.render import (
    file_signature,
    fingerprint,
    is_fresh,
    load_cache,
    record,
    stable_seed,
)

WF = cc.BASE_DIR / "workflows" / "image" / "t2i_mv_api.json"


def _history(prompt_id="p1"):
  return {
      prompt_id: {
          "status": {"status_str": "success", "messages": []},
          "outputs": {"9": {"images": [{
              "filename": "001_00001.png", "subfolder": "keyframe",
          }]}},
      }
  }


class RenderCacheTests(unittest.TestCase):
  def test_fingerprint_is_stable_and_input_sensitive(self):
    base = fingerprint("keyframe", 1, "a scene", 123)
    self.assertEqual(base, fingerprint("keyframe", 1, "a scene", 123))
    self.assertNotEqual(base, fingerprint("keyframe", 1, "another scene", 123))
    self.assertNotEqual(base, fingerprint("keyframe", 1, "a scene", 124))

  def test_stable_seed_is_reproducible(self):
    self.assertEqual(stable_seed("video", 1, "pan", 4.0), stable_seed("video", 1, "pan", 4.0))
    self.assertNotEqual(stable_seed("video", 1, "pan", 4.0), stable_seed("video", 2, "pan", 4.0))

  def test_file_signature_tracks_changes(self):
    with tempfile.TemporaryDirectory() as tmp:
      path = Path(tmp) / "001.png"
      path.write_bytes(b"one")
      before = file_signature(path)
      path.write_bytes(b"two")
      self.assertNotEqual(before, file_signature(path))

  def test_is_fresh_requires_file_and_matching_fingerprint(self):
    with tempfile.TemporaryDirectory() as tmp:
      out = Path(tmp)
      shot = out / "001.png"
      fp = fingerprint("a")
      self.assertFalse(is_fresh(out, "keyframe_1", fp, shot))
      shot.write_bytes(b"png")
      self.assertFalse(is_fresh(out, "keyframe_1", fp, shot))
      record(out, "keyframe_1", fp)
      self.assertTrue(is_fresh(out, "keyframe_1", fp, shot))
      self.assertFalse(is_fresh(out, "keyframe_1", fingerprint("b"), shot))
      self.assertEqual(load_cache(out)["keyframe_1"], fp)


class FingerprintResumeTests(unittest.TestCase):
  def _render(self, keyframes, comfy_out, prompt):
    def fake_queue(tasks):
      return {1: {"prompt_id": "p1", "error": None}}

    with patch.object(comfy, "COMFY_OUTPUT_DIR", comfy_out), \
         patch.object(comfy, "queue_prompts", side_effect=fake_queue) as enqueue, \
         patch.object(comfy, "wait_for_all", return_value={
             1: {"status": "success", "prompt_id": "p1", "error": None,
                 "history": _history()["p1"]},
         }), \
         patch.object(comfy, "free_vram"):
      status = wr.render_keyframes(
          WF, {"character_anchor": "", "style_suffix": "", "negative_prompt": ""},
          [{"shot_id": 1, "keyframe_t2i_prompt": prompt}], keyframes, mode="mv",
      )
    return status, enqueue.call_count

  def test_unchanged_prompt_skips_and_changed_prompt_rerenders(self):
    with tempfile.TemporaryDirectory() as tmp:
      root = Path(tmp)
      keyframes, comfy_out = root / "keyframes", root / "comfy_out"
      (comfy_out / "keyframe").mkdir(parents=True)
      keyframes.mkdir()
      (comfy_out / "keyframe" / "001_00001.png").write_bytes(b"png")

      status, calls = self._render(keyframes, comfy_out, "a scene")
      self.assertEqual(status, {1: "success"})
      self.assertEqual(calls, 1)

      status, calls = self._render(keyframes, comfy_out, "a scene")
      self.assertEqual(status, {1: "skipped"})
      self.assertEqual(calls, 0)

      status, calls = self._render(keyframes, comfy_out, "another scene")
      self.assertEqual(status, {1: "success"})
      self.assertEqual(calls, 1)


if __name__ == "__main__":
  unittest.main()
