"""Audit regressions use opaque fixture bytes and mocked probes; no model or media generation."""
from pathlib import Path
import tempfile
import unittest

from ai_studio.core.cache.voice import bind_voice, matching_voice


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
