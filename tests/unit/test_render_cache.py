"""Offline tests for content-fingerprint based resume."""
import tempfile
import unittest
from pathlib import Path

from ai_studio.core.cache.render import (
    file_signature,
    fingerprint,
    stable_seed,
)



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

if __name__ == "__main__":
  unittest.main()
