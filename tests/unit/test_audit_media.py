"""Audit regressions use opaque fixture bytes and mocked probes; no model or media generation."""
import contextlib
import io
import json
import math
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from ai_studio.cli import run_comic, run_mv
from tests.fixtures import legacy_comic as comic
from tests.fixtures import legacy_mv as mv
from ai_studio.core.media import utils as media_utils
from ai_studio.core.cache.voice import bind_voice, matching_voice


class TimingTests(unittest.TestCase):
  def test_asr_two_lyric_shots_no_intro_cover_eight_seconds(self):
    shots = [{"shot_id": 1, "narration": "Line A", "duration": 4},
             {"shot_id": 2, "narration": "Line B", "duration": 4}]
    project = {"music": {"lyrics": "Line A\nLine B"}, "shots": shots[::-1]}
    segs = [{"subtitle_text": "Line A", "start_time": 0.05, "end_time": 3.0},
            {"subtitle_text": "Line B", "start_time": 4, "end_time": 7.0}]
    with tempfile.TemporaryDirectory() as tmp:
      out = Path(tmp)
      song = out / "song.flac"
      song.write_bytes(b"opaque test fixture")
      with (patch.object(mv, "_asr_lines", return_value=segs),
            patch.object(mv, "_trim_audio_by_asr", return_value=(song, 0)),
            patch.object(mv, "media_dur", return_value=8)):
        audio, durs = mv.step1b_prepare(project, out)
      self.assertEqual(audio, song)
      self.assertEqual(durs, [4, 4])
      mv._write_subtitles(project, shots, durs, out)
      self.assertIn("00:00:04,000 --> 00:00:08,000", (out / "字幕.srt").read_text())

  def test_real_lyric_indices_preserve_middle_instrumental_and_outro(self):
    shots = [{"narration": text, "duration": dur} for text, dur in
             [("", 1), ("line A", 2), ("", 1), ("line B", 2), ("", 2)]]
    self.assertEqual(mv._shot_durations(shots, [1, 4], 8), [1, 2, 1, 2, 2])

  def test_no_asr_or_unusable_timestamp_falls_back_without_losing_time(self):
    shots = [{"duration": 2}, {"duration": 3, "narration": "A"}]
    for starts in ([], [0], [12], [math.nan]):
      with self.subTest(starts=starts):
        self.assertEqual(mv._shot_durations(shots, starts, 10), [4, 6])
    with self.assertRaisesRegex(ValueError, "不匹配"):
      mv._shot_durations(shots, [1, 2], 10)

  def test_source_duration_required(self):
    with tempfile.TemporaryDirectory() as tmp, patch.object(mv, "media_dur", return_value=0):
      (Path(tmp) / "song.flac").write_bytes(b"unreadable")
      with self.assertRaisesRegex(RuntimeError, "音轨时长"):
        mv.step1b_prepare({"shots": [{"shot_id": 1, "duration": 4}]}, Path(tmp))


class SourceProtectionTests(unittest.TestCase):
  def test_long_tail_and_missing_source_fail_without_any_regeneration(self):
    with tempfile.TemporaryDirectory() as tmp:
      out = Path(tmp)
      original, cleaned = out / "song.flac", out / "song_clean.flac"
      cleaned.write_bytes(b"previous master")
      original.write_bytes(b"source")
      with (patch.object(mv, "tail_silence", return_value=4),
            patch.object(mv, "step1_generate_song", side_effect=AssertionError("not allowed")) as generate):
        with self.assertRaisesRegex(RuntimeError, "尾部静音"):
          mv.step1c_qc_song({}, out)
        self.assertEqual(original.read_bytes(), b"source")
        self.assertEqual(cleaned.read_bytes(), b"previous master")
        original.unlink()
        with self.assertRaisesRegex(RuntimeError, "缺少"):
          mv.step1c_qc_song({}, out)
        self.assertEqual(cleaned.read_bytes(), b"previous master")
        generate.assert_not_called()

  def test_tail_qc_stops_main_before_preparation_or_render(self):
    with tempfile.TemporaryDirectory() as tmp:
      project = Path(tmp)
      (project / "project.json").write_text(json.dumps({"shots": [
          {"shot_id": 1, "duration": 4, "h3_motion_prompt": "pan"}]}))
      out = project / "output"
      out.mkdir()
      (out / "song.wav").write_bytes(b"source")
      with (patch.object(mv.sys, "stdin", io.StringIO()),
            patch.object(mv.sys, "argv", ["ai_studio.cli.run_mv", str(project)]),
            patch.object(mv, "tail_silence", return_value=6),
            patch.object(mv, "step1b_prepare") as prepare,
            patch.object(mv, "run_acestep", side_effect=AssertionError) as generator,
            patch.object(mv, "render_keyframes") as render,
            contextlib.redirect_stdout(io.StringIO()) as log):
        with self.assertRaises(SystemExit) as failure:
          mv._legacy_main()
      self.assertEqual(failure.exception.code, 1)
      self.assertIn(str(project), log.getvalue())  # external path printed successfully
      self.assertIn("尾部静音", log.getvalue())
      prepare.assert_not_called()
      render.assert_not_called()
      generator.assert_not_called()
      self.assertEqual((out / "song.wav").read_bytes(), b"source")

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

  def test_failed_clean_edit_keeps_last_good_bytes(self):
    def fail_after_write(args, **kwargs):
      Path(args[-1]).write_bytes(b"partial")
      raise RuntimeError("disk failure")
    with tempfile.TemporaryDirectory() as tmp:
      out = Path(tmp)
      original, cleaned = out / "song.flac", out / "song_clean.flac"
      original.write_bytes(b"original")
      cleaned.write_bytes(b"last good edit")
      with (patch.object(mv, "media_dur", return_value=8),
            patch.object(mv, "run_ffmpeg", side_effect=fail_after_write)):
        with self.assertRaisesRegex(RuntimeError, "disk failure"):
          mv._trim_audio_by_asr(original, [], out, 14, 4, 7)
      self.assertEqual(original.read_bytes(), b"original")
      self.assertEqual(cleaned.read_bytes(), b"last good edit")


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

  def test_stale_voice_is_preserved_and_stage_stops_before_submission(self):
    bind_voice(self.asset, self.project, self.shot)
    orig = self.asset.read_bytes()
    with (patch.object(comic, "_qwen3_tts_batch", side_effect=AssertionError) as batch,
          patch.object(comic, "_edge_tts_one", side_effect=AssertionError) as fallback):
      for change in [{"speaker": "B"}, {"narration": "new line"}]:
        with self.subTest(change=change), self.assertRaisesRegex(RuntimeError, "不会覆盖"):
          comic.step1b_generate_voices(self.project, [{**self.shot, **change}], self.out)
      batch.assert_not_called()
      fallback.assert_not_called()
    self.assertEqual(self.asset.read_bytes(), orig)

  def test_composition_uses_only_exact_current_voice(self):
    bind_voice(self.asset, self.project, self.shot)
    (self.out / "bgm.wav").write_bytes(b"existing")
    (self.out / "shot_001.mp4").write_bytes(b"existing")
    for change, expect in [({}, True), ({"narration": ""}, False),
                           ({"narration": "changed"}, False), ({"speaker": "B"}, False)]:
      with (self.subTest(change=change),
          patch.object(comic, "media_dur", return_value=5),
          patch.object(comic, "run_ffmpeg") as ffmpeg,
          patch.object(comic, "concat_video_segments", return_value=self.out / "segments"),
          patch.object(comic, "finalize_movie", return_value=self.out / "成片.mp4")):
        comic.step4_compose({"h3_ambience": False}, [{**self.shot, **change}], [5], self.out)
        self.assertEqual(any(str(self.asset) in call.args[0] for call in ffmpeg.call_args_list), expect)

  def test_confirm_cli_for_external_project_only_binds_existing_file(self):
    (self.project_dir / "project.json").write_text(json.dumps(self.project))
    orig = self.asset.read_bytes()
    with (patch.object(comic.sys, "stdin", io.StringIO()),
          patch.object(comic.sys, "argv", ["ai_studio.cli.run_comic", str(self.project_dir), "--confirm-voice", "1"]),
          patch.object(comic, "media_dur", return_value=4),
          patch.object(comic, "run_pipeline", side_effect=AssertionError) as pipeline):
      comic._legacy_main()
    pipeline.assert_not_called()
    self.assertEqual(self.asset.read_bytes(), orig)
    self.assertEqual(matching_voice(self.tts, self.project, self.shot), self.asset)

  def test_external_project_main_accepts_path_without_rebasing(self):
    (self.project_dir / "project.json").write_text(json.dumps(self.project))
    with (patch.object(comic.sys, "stdin", io.StringIO()),
          patch.object(comic.sys, "argv", ["ai_studio.cli.run_comic", str(self.project_dir / "project.json")]),
          patch.object(comic, "run_pipeline") as pipeline, contextlib.redirect_stdout(io.StringIO()) as log):
      comic._legacy_main()
    pipeline.assert_called_once()
    self.assertIn(str(self.project_dir), log.getvalue())


class StrictEntrypointArgsTests(unittest.TestCase):
  def _assert_rejected_before_project_resolution(self, entry, *args):
    with tempfile.TemporaryDirectory() as tmp:
      path = Path(tmp)
      (path / "project.json").write_text("{}")
      argv = [entry.__name__ + ".py", *(str(path) if a == "PROJECT" else a for a in args)]
      with (patch.object(sys, "argv", argv),
            patch("ai_studio.core.comfy.client.resolve_target_dir") as resolver,
            patch("ai_studio.core.production.director_job.director_status") as director_status,
            contextlib.redirect_stdout(io.StringIO()) as log):
        failure = entry.main()
      self.assertNotEqual(failure, 0)
      self.assertIn("用法", log.getvalue())
      resolver.assert_not_called()
      director_status.assert_not_called()
      self.assertEqual(list(path.iterdir()), [path / "project.json"])

  def test_comic_rejects_misspelled_unknown_or_malformed_confirmation(self):
    for args in (("PROJECT", "--confirm-voic", "1"),
                 ("PROJECT", "--unknown"),
                 ("PROJECT", "--confirm-voice"),
                 ("PROJECT", "--confirm-voice", "0"),
                 ("PROJECT", "--confirm-voice", "bad"),
                 ("PROJECT", "--confirm-voice", "1", "--unknown"),
                 ("--confirm-voice",)):
      with self.subTest(args=args):
        self._assert_rejected_before_project_resolution(run_comic, *args)

  def test_mv_rejects_unexpected_suffix_or_comic_command(self):
    for args in (("PROJECT", "--confirm-voice", "1"),
                 ("PROJECT", "--unknown"),
                 ("--unknown",)):
      with self.subTest(args=args):
        self._assert_rejected_before_project_resolution(run_mv, *args)
