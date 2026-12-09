"""Offline tests for MV song parameters: duration budget, structure markers, tag sanitising."""
import contextlib
import io
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import run_mv
from core.project import validate_project

LONG_LYRICS = "\n".join(f"第{i}句歌词内容" for i in range(1, 9))
LONG_CHARS = 56  # 8 行 x 7 个可计数字符


def _generate(music_cfg: dict) -> tuple:
  """Run step1 with a stubbed backend and return (tags, lyrics, duration)."""
  with tempfile.TemporaryDirectory() as tmp:
    with patch.object(run_mv, "run_acestep", return_value=True) as backend:
      run_mv.step1_generate_song(music_cfg, Path(tmp))
  args = backend.call_args.args
  return args[1], args[2], args[3]


class DurationBudgetTests(unittest.TestCase):
  def test_too_short_request_is_raised_to_budget(self):
    self.assertEqual(
        run_mv._estimate_song_duration(LONG_LYRICS, 20.0, 8.0, 7.0),
        round(LONG_CHARS / 2.7 + 15.0, 1),
    )

  def test_too_long_request_still_converges(self):
    self.assertEqual(
        run_mv._estimate_song_duration(LONG_LYRICS, 200.0, 8.0, 7.0),
        round(LONG_CHARS / 2.7 + 15.0, 1),
    )

  def test_request_inside_window_is_untouched(self):
    self.assertEqual(run_mv._estimate_song_duration(LONG_LYRICS, 45.0, 8.0, 7.0), 45.0)

  def test_short_lyrics_are_untouched(self):
    self.assertEqual(run_mv._estimate_song_duration("一句歌词", 20.0, 8.0, 7.0), 20.0)

  def test_custom_targets_widen_the_floor(self):
    self.assertEqual(
        run_mv._estimate_song_duration(LONG_LYRICS, 20.0, 12.0, 10.0),
        round(LONG_CHARS / 2.7 + 22.0, 1),
    )

  def test_fullwidth_instruction_line_is_not_counted(self):
    base = run_mv._estimate_song_duration(LONG_LYRICS, 20.0, 8.0, 7.0)
    with_note = run_mv._estimate_song_duration(
        "（instrumental intro）\n" + LONG_LYRICS, 20.0, 8.0, 7.0
    )
    self.assertEqual(base, with_note)


class StructureMarkerTests(unittest.TestCase):
  def test_injected_markers_are_official_and_empty(self):
    _tags, lyrics, _duration = _generate({"lyrics": LONG_LYRICS, "duration": 60.0})
    self.assertTrue(lyrics.startswith("[Intro]\n\n"))
    self.assertTrue(lyrics.endswith("\n\n[Outro]"))
    self.assertNotIn("(instrumental intro)", lyrics)
    self.assertNotIn("[end]", lyrics)

  def test_existing_markers_are_not_duplicated(self):
    authored = "[Intro]\n\n[verse]\n" + LONG_LYRICS + "\n\n[Outro]"
    _tags, lyrics, _duration = _generate({"lyrics": authored, "duration": 60.0})
    self.assertEqual(lyrics.count("[Intro]"), 1)
    self.assertEqual(lyrics.count("[Outro]"), 1)

  def test_authored_parenthetical_instruction_is_stripped(self):
    authored = "[intro]\n(instrumental intro)\n\n[verse]\n" + LONG_LYRICS
    _tags, lyrics, _duration = _generate({"lyrics": authored, "duration": 60.0})
    self.assertNotIn("(instrumental intro)", lyrics)
    self.assertIn("[intro]", lyrics)
    self.assertIn("第1句歌词内容", lyrics)

  def test_fullwidth_parenthetical_instruction_is_stripped(self):
    authored = "[intro]\n（instrumental intro）\n\n[verse]\n" + LONG_LYRICS
    _tags, lyrics, _duration = _generate({"lyrics": authored, "duration": 60.0})
    self.assertNotIn("（instrumental intro）", lyrics)
    self.assertIn("第1句歌词内容", lyrics)

  def test_lyrics_that_become_empty_warn_about_instrumental(self):
    with tempfile.TemporaryDirectory() as tmp:
      buf = io.StringIO()
      with patch.object(run_mv, "run_acestep", return_value=True) as backend, \
           contextlib.redirect_stdout(buf):
        run_mv.step1_generate_song({"lyrics": "(instrumental intro)", "duration": 60.0}, Path(tmp))
    self.assertEqual(backend.call_args.args[2], "")
    self.assertIn("纯器乐", buf.getvalue())


class TagSanitisingTests(unittest.TestCase):
  def test_bpm_and_key_are_dropped_when_params_are_set(self):
    tags = run_mv._sanitize_music_tags("pop, piano, 128 bpm, G major", True, 128, "G major")
    self.assertNotIn("bpm", tags.lower())
    self.assertNotIn("major", tags.lower())
    self.assertIn("pop", tags)
    self.assertIn("piano", tags)

  def test_bpm_and_key_are_kept_without_params(self):
    tags = run_mv._sanitize_music_tags("pop, 128 bpm, G major", True)
    self.assertIn("128 bpm", tags)
    self.assertIn("G major", tags)

  def test_vocal_conflicting_tags_are_still_purged(self):
    tags = run_mv._sanitize_music_tags("pop, no vocals, instrumental", True)
    self.assertNotIn("no vocals", tags)
    self.assertNotIn("instrumental", tags)

  def test_step1_passes_sanitised_tags_and_budget(self):
    tags, _lyrics, duration = _generate({
        "lyrics": LONG_LYRICS,
        "tags": "pop, piano, 128 bpm, G major",
        "bpm": 128,
        "keyscale": "G major",
        "duration": 20.0,
    })
    self.assertNotIn("bpm", tags.lower())
    self.assertNotIn("major", tags.lower())
    self.assertEqual(duration, round(LONG_CHARS / 2.7 + 15.0, 1))


class ProjectValidationTests(unittest.TestCase):
  def test_intro_and_outro_targets_must_be_positive(self):
    for key in ("intro_target", "outro_target"):
      with self.subTest(key=key):
        project = {
            "music": {"lyrics": "[Instrumental]", key: 0},
            "shots": [{"shot_id": 1, "duration": 5.0, "h3_motion_prompt": "pan"}],
        }
        with self.assertRaises(ValueError) as ctx:
          validate_project(project, "mv.json")
        self.assertIn(f"music.{key}", str(ctx.exception))


if __name__ == "__main__":
  unittest.main()
