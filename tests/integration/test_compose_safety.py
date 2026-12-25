"""Safety tests: atomic publish and explicit project selection."""
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from ai_studio.core.comfy.client import resolve_target_dir
from ai_studio.core.media.utils import finalize_movie


class FinalizeMovieTests(unittest.TestCase):
  def test_archives_old_and_publishes_new(self):
    with tempfile.TemporaryDirectory() as tmp:
      out = Path(tmp)
      old = out / "成片.mp4"
      old.write_bytes(b"old-cut")
      tmp_new = out / "tmp.mp4"
      tmp_new.write_bytes(b"new-cut")

      result = finalize_movie(tmp_new, out)

      self.assertEqual(result, out / "成片.mp4")
      self.assertEqual((out / "成片.mp4").read_bytes(), b"new-cut")
      archived = list(out.glob("成片_旧版_*.mp4"))
      self.assertEqual(len(archived), 1)
      self.assertEqual(archived[0].read_bytes(), b"old-cut")
      self.assertFalse(tmp_new.exists())

  def test_temp_move_failure_leaves_old_intact(self):
    with tempfile.TemporaryDirectory() as tmp:
      out = Path(tmp)
      (out / "成片.mp4").write_bytes(b"old-cut")
      tmp_new = out / "tmp.mp4"
      tmp_new.write_bytes(b"new-cut")

      with patch("ai_studio.core.media.utils.os.replace", side_effect=OSError("disk full")):
        with self.assertRaises(OSError):
          finalize_movie(tmp_new, out)

      self.assertEqual((out / "成片.mp4").read_bytes(), b"old-cut")


class ResolveTargetDirTests(unittest.TestCase):
  def _make(self, root: Path, names: dict[str, float]) -> None:
    for name, mtime in names.items():
      project = root / "projects" / "comic" / name / "project.json"
      project.parent.mkdir(parents=True)
      project.write_text("{}", encoding="utf-8")
      import os
      os.utime(project, (mtime, mtime))

  def test_prompts_and_returns_selected(self):
    with tempfile.TemporaryDirectory() as tmp:
      root = Path(tmp)
      self._make(root, {"ep1": 1000, "ep2": 2000})
      with patch("ai_studio.core.comfy.client.BASE_DIR", root), \
           patch.object(sys.stdin, "isatty", return_value=True), \
           patch("builtins.input", return_value="1") as ask:
        chosen = resolve_target_dir(["ai_studio.cli.run_comic"], root / "projects" / "comic", "hint")

      self.assertEqual(chosen, root / "projects" / "comic" / "ep2")
      ask.assert_called_once()

  def test_non_interactive_refuses_to_guess(self):
    with tempfile.TemporaryDirectory() as tmp:
      root = Path(tmp)
      self._make(root, {"ep1": 1000, "ep2": 2000})
      with patch("ai_studio.core.comfy.client.BASE_DIR", root), \
           patch.object(sys.stdin, "isatty", return_value=False):
        with self.assertRaisesRegex(RuntimeError, "请传入"):
          resolve_target_dir(["ai_studio.cli.run_comic"], root / "projects" / "comic", "hint")


if __name__ == "__main__":
  unittest.main()