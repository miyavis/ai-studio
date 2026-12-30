"""Audit regressions use opaque fixture bytes and mocked probes; no model or media generation."""
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from ai_studio.core.media import utils as media_utils
from ai_studio.core.cache.voice import bind_voice, matching_voice


class SourceProtectionTests(unittest.TestCase):
  def test_tail_detector_eof_closed_silence_and_failure(self):
    with tempfile.TemporaryDirectory() as tmp, patch.object(media_utils, "media_dur", return_value=8):
      path = Path(tmp) / "existing.wav"
      path.write_bytes(b"fixture")
      for end, expected in [(8, 4), (6, 0)]:
        fake = subprocess.CompletedProcess([], 0, stderr=f"silence_start: 4\nsilence_end: {end}", stdout="")
        with patch.object(media_utils, "run_ffmpeg", return_value=fake) as probe:
          self.assertEqual(media_utils.tail_silence(path), expected)
          self.assertTrue(probe.call_args.kwargs["check"])
      with patch.object(media_utils, "run_ffmpeg", side_effect=RuntimeError("probe failed")):
        with self.assertRaisesRegex(RuntimeError, "probe failed"):
          media_utils.tail_silence(path)

class DialogueBindingTests(unittest.TestCase):
  def setUp(self):
    tmp = tempfile.TemporaryDirectory()
    self.addCleanup(tmp.cleanup)
    self.project_dir = Path(tmp.name)
    self.out = self.project_dir / "output"
    self.tts = self.out / "tts"
    self.tts.mkdir(parents=True)
    self.asset = self.tts / "voice_001.flac"
    self.asset.write_bytes(b"reviewed speech fixture" * 20)
    self.shot = {"shot_id": 1, "duration": 5, "speaker": "A", "narration": "line", "h3_motion_prompt": "pan"}
    self.project = {"shots": [self.shot]}

  def test_binding_checks_dialogue_speaker_and_audio_bytes(self):
    self.assertIsNone(matching_voice(self.tts, self.project, self.shot))
    bind_voice(self.asset, self.project, self.shot)
    self.assertEqual(matching_voice(self.tts, self.project, self.shot), self.asset)
    for change in [{"narration": ""}, {"narration": "new line"}, {"speaker": "B"}]:
      with self.subTest(change=change):
        self.assertIsNone(matching_voice(self.tts, self.project, {**self.shot, **change}))
    self.assertIsNone(matching_voice(self.tts, {"tts_enabled": False}, self.shot))
    self.asset.write_bytes(b"changed recording")
    self.assertIsNone(matching_voice(self.tts, self.project, self.shot))
