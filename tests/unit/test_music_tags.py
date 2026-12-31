"""Test ACE-Step tags at the actual production music intent boundary."""
import unittest

from ai_studio.core.music.config import intent


class MusicTagTests(unittest.TestCase):
    def tags(self, tags, *, has_lyrics=True, bpm=0, keyscale=""):
        project = {"music": {"tags": tags, "duration": 6, "bpm": bpm,
                             "keyscale": keyscale,
                             "lyrics": "Original fixture" if has_lyrics else "[Instrumental]"}}
        return intent(project, "ace-step-turbo", "song" if has_lyrics else "instrumental")["tags"]

    def test_vocal_conflict_tags_removed_when_lyrics_present(self):
        out = self.tags("pop, no vocals, piano, instrumental")
        self.assertNotIn("no vocals", out)
        self.assertNotIn("instrumental", out)
        self.assertIn("piano", out)

    def test_instrumental_tags_kept_for_instrumental_tracks(self):
        out = self.tags("lofi, instrumental only, no vocals", has_lyrics=False)
        self.assertIn("instrumental only", out)
        self.assertIn("no vocals", out)

    def test_bpm_and_key_removed_when_driven_by_parameters(self):
        out = self.tags("pop, 120 bpm, A minor", bpm=120, keyscale="A minor")
        self.assertNotIn("bpm", out)
        self.assertNotIn("minor", out)

    def test_bpm_and_key_kept_without_parameters(self):
        out = self.tags("pop, 128 bpm, G major")
        self.assertIn("128 bpm", out)
        self.assertIn("G major", out)

    def test_keyword_list_is_not_silently_truncated(self):
        tags = ", ".join(f"tag{i}" for i in range(15))
        self.assertEqual(self.tags(tags, has_lyrics=False), tags)


if __name__ == "__main__":
    unittest.main()
