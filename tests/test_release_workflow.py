"""Unit tests for version-driven, non-destructive release selection."""
import importlib.util
import unittest
from pathlib import Path

spec = importlib.util.spec_from_file_location("release_version", Path(__file__).resolve().parents[1] / ".github/scripts/release.py")
release = importlib.util.module_from_spec(spec)
spec.loader.exec_module(release)

SHA = "a" * 40
OTHER = "b" * 40
NOTES = """# Changelog

## [0.7.1] - 2026-12-25

- New feature.

## [0.7.0] - 2026-12-24

- Old feature.
"""


class ReleaseSelectionTests(unittest.TestCase):
    def plan(self, tags=(), **overrides):
        args = dict(event="push", ref_type="branch", ref_name="main", input_tag="",
                    head=SHA, remote_main=SHA, tags=tags, text=NOTES)
        args.update(overrides)
        return release.plan_release(**args)

    def test_new_version_creates_tag_and_release(self):
        plan = self.plan(["0.7.0"])
        self.assertEqual(plan["action"], "create")
        self.assertEqual(plan["tag"], "0.7.1")
        self.assertEqual(plan["notes"], "- New feature.\n")

    def test_existing_normalized_tag_skips(self):
        for existing in (["0.7.1"], ["v0.7.1"], ["0.7.1", "0.7.0"]):
            with self.subTest(existing=existing):
                self.assertEqual(self.plan(existing)["action"], "skip")

    def test_older_or_stale_main_skips(self):
        self.assertEqual(self.plan(["0.8.0"])["action"], "skip")
        self.assertEqual(self.plan(["0.7.0"], remote_main=OTHER)["action"], "skip")
        self.assertEqual(self.plan([], ref_name="feature")["action"], "skip")

    def test_manual_and_tag_trigger_only_existing_valid_tag(self):
        p = self.plan(["v0.7.0"], event="workflow_dispatch", input_tag="v0.7.0")
        self.assertEqual(p["action"], "existing")
        self.assertEqual(p["notes"], "- Old feature.\n")
        p = self.plan(["0.7.1"], ref_type="tag", ref_name="0.7.1")
        self.assertEqual(p["action"], "existing")
        for requested in ("0.7.0", "../bad", "v0.07.1", "0.8.0"):
            with self.subTest(requested=requested), self.assertRaises(ValueError):
                self.plan(["0.7.1"], event="workflow_dispatch", input_tag=requested)

    def test_missing_empty_and_duplicate_notes_block(self):
        for text in ("# Changelog\n", "## [0.7.1]\n", NOTES + "\n## [0.7.1]\nDuplicate\n"):
            with self.subTest(text=text), self.assertRaises(ValueError):
                self.plan(["0.7.0"], text=text)

    def test_remote_refs_parse_stable_tags_only(self):
        output = f"{SHA}\trefs/heads/main\n{OTHER}\trefs/tags/0.7.0\n{SHA}\trefs/tags/v0.7.1\n{SHA}\trefs/tags/0.8.0-beta\n"
        head, tags = release.parse_remote_refs(output)
        self.assertEqual(head, SHA)
        self.assertEqual(tags, {"0.7.0", "v0.7.1"})

    def test_action_rechecks_current_main_before_mutation(self):
        from unittest.mock import patch
        plan = self.plan(["0.7.0"])
        with patch.object(release, "remote_refs", return_value=(OTHER, {"0.7.0"})), patch.object(release, "call") as call:
            release.publish(plan, SHA)
            call.assert_not_called()

    def test_action_does_not_modify_existing_alias_on_race(self):
        from unittest.mock import patch
        plan = self.plan(["0.7.0"])
        with patch.object(release, "remote_refs", return_value=(SHA, {"v0.7.1"})), patch.object(release, "call") as call:
            release.publish(plan, SHA)
            call.assert_not_called()

    def test_new_tag_and_release_are_created_once_for_tested_sha(self):
        from unittest.mock import patch, MagicMock
        calls = []
        def fake_call(*args):
            calls.append(args)
            if args[:3] == ("git", "ls-remote", "origin"):
                return f"{SHA}\trefs/tags/0.7.1"
            if args[:3] == ("gh", "release", "create"):
                self.assertEqual(Path(args[-1]).read_text(), "- New feature.\n")
            return ""
        with patch.object(release, "remote_refs", return_value=(SHA, {"0.7.0"})), patch.object(release, "call", side_effect=fake_call), patch.object(release.subprocess, "run", return_value=MagicMock(returncode=1)):
            release.publish(self.plan(["0.7.0"]), SHA)
        self.assertIn(("git", "push", "origin", SHA + ":refs/tags/0.7.1"), calls)
        self.assertTrue(any(c[:4] == ("gh", "release", "create", "0.7.1") for c in calls))
        self.assertFalse(any("edit" in c or "--force" in c for c in calls))

    def test_existing_release_is_never_edited(self):
        from unittest.mock import patch, MagicMock
        plan = self.plan(["0.7.1"], ref_type="tag", ref_name="0.7.1")
        with patch.object(release, "call", side_effect=[SHA, f"{SHA}\trefs/tags/0.7.1"]) as call, patch.object(release.subprocess, "run", return_value=MagicMock(returncode=0)):
            release.publish(plan, SHA)
        self.assertEqual(2, call.call_count)

    def test_tag_push_cannot_publish_different_commit(self):
        from unittest.mock import patch
        plan = self.plan(["0.7.1"], ref_type="tag", ref_name="0.7.1")
        with patch.object(release, "call", return_value=OTHER), self.assertRaises(RuntimeError):
            release.publish(plan, SHA)


if __name__ == "__main__":
    unittest.main()
