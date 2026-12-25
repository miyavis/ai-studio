"""Offline tests for the shared ACE-Step tag sanitizer."""
import unittest

from ai_studio.core.media.tags import TAG_KEYWORD_LIMIT, sanitize_music_tags


class SanitizeTests(unittest.TestCase):
    def test_vocal_conflict_tags_removed_when_lyrics_present(self):
        out = sanitize_music_tags("pop, no vocals, piano", has_lyrics=True)
        self.assertNotIn("no vocals", out)
        self.assertIn("piano", out)

    def test_instrumental_tags_kept_for_instrumental_tracks(self):
        out = sanitize_music_tags("lofi, instrumental only, no vocals", has_lyrics=False)
        self.assertIn("instrumental only", out)
        self.assertIn("no vocals", out)

    def test_bpm_and_key_removed_when_driven_by_parameters(self):
        out = sanitize_music_tags("pop, 120 bpm, A minor", has_lyrics=True, bpm=120, keyscale="A minor")
        self.assertNotIn("bpm", out)
        self.assertNotIn("minor", out)

    def test_bpm_and_key_kept_without_parameters(self):
        out = sanitize_music_tags("pop, 128 bpm, G major", has_lyrics=True)
        self.assertIn("128 bpm", out)
        self.assertIn("G major", out)

    def test_instrumental_tag_removed_when_lyrics_present(self):
        out = sanitize_music_tags("pop, no vocals, instrumental", has_lyrics=True)
        self.assertNotIn("no vocals", out)
        self.assertNotIn("instrumental", out)

    def test_keyword_limit_is_reported_not_truncated(self):
        tags = ", ".join(f"tag{i}" for i in range(TAG_KEYWORD_LIMIT + 3))
        out = sanitize_music_tags(tags, has_lyrics=False)
        self.assertEqual(out, tags)


if __name__ == "__main__":
    unittest.main()
