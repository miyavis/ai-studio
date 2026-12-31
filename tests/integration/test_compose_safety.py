"""Formal composition must use an explicit, new project-local export."""
import tempfile
import unittest
from pathlib import Path

from ai_studio.core.production import director_compose as compose
from ai_studio.core.production.pipeline import Blocked


class ComposeDestinationTests(unittest.TestCase):
    def test_requires_new_export_and_keeps_old_delivery(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            (root / "output").mkdir()
            old = root / "output" / "finished.mp4"
            old.write_bytes(b"approved old cut")
            with self.assertRaises(FileExistsError):
                compose._destination(root, "output/finished.mp4")
            self.assertEqual(old.read_bytes(), b"approved old cut")
            rel, new = compose._destination(root, "output/new.mp4")
            self.assertEqual(rel, "output/new.mp4")
            self.assertEqual(new, root / "output/new.mp4")
            self.assertFalse(new.exists())

    def test_rejects_draft_or_shot_destination_for_formal_delivery(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            for target in ("output/drafts/sample.mp4", "output/shot_001.mp4", "final.mp4"):
                with self.subTest(target=target), self.assertRaises(Blocked):
                    compose._destination(root, target)
