import tempfile
import unittest
from pathlib import Path

from ai_studio.core.review.mv import approve, digest


class ReviewTests(unittest.TestCase):
  def test_video_approval_cannot_be_written_before_video_exists(self):
    with tempfile.TemporaryDirectory() as tmp:
      root = Path(tmp)
      shot, video, review = {"shot_id": 2}, root / "shot_002.mp4", root / "review"
      marker = review / "videos" / "002.ok"
      with self.assertRaises(FileNotFoundError):
        approve([shot], root, review, "videos", [2])
      self.assertFalse(marker.exists())
      video.write_bytes(b"reviewed contents")
      approve([shot], root, review, "videos", [2])
      self.assertEqual(marker.read_text(encoding="ascii"), digest(video))
