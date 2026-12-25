import tempfile
import unittest
from pathlib import Path

from ai_studio.core.review.mv import approve, check_review


class ReviewTests(unittest.TestCase):
  def test_approval_tracks_file_content(self):
    with tempfile.TemporaryDirectory() as tmp:
      root = Path(tmp)
      shots = [{"shot_id": 1}]
      image = root / "001.png"
      image.write_bytes(b"first")
      with self.assertRaises(RuntimeError):
        check_review(shots, root, root / "review", "images")
      approve(shots, root, root / "review", "images", [1])
      check_review(shots, root, root / "review", "images")
      image.write_bytes(b"changed")
      with self.assertRaises(RuntimeError):
        check_review(shots, root, root / "review", "images")

  def test_missing_video_cannot_pass(self):
    with tempfile.TemporaryDirectory() as tmp:
      root = Path(tmp)
      with self.assertRaises(RuntimeError):
        check_review([{"shot_id": 2}], root, root / "review", "videos")
