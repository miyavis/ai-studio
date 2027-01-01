"""Exercise real NTFS inheritance and the production no-overwrite contract."""
import hashlib
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from ai_studio.core.media.publication import publish_file, publish_tree
from ai_studio.core.production.shot_pipeline import evidence


class PublicationTests(unittest.TestCase):
    def setUp(self):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.output = Path(root.name) / "project"
        self.output.mkdir()
        private = tempfile.TemporaryDirectory(dir=root.name)
        self.addCleanup(private.cleanup)
        self.private = Path(private.name)
        self.source = self.private / "original.mp4"
        self.source.write_bytes(b"bound media" * 256)
        self.digest = hashlib.sha256(self.source.read_bytes()).hexdigest()

    def test_guard_and_collision_leave_no_partial_media(self):
        dst = self.output / "master.mp4"

        def conflict():
            dst.write_bytes(b"concurrent exporter")

        with self.assertRaises(FileExistsError):
            publish_file(self.source, dst, self.digest, guard=conflict)
        self.assertEqual(dst.read_bytes(), b"concurrent exporter")
        self.assertEqual(list(self.output.iterdir()), [dst])

    def test_refused_bundle_never_publishes(self):
        def refuse():
            raise ValueError("approval changed")
        with self.assertRaisesRegex(ValueError, "approval changed"):
            publish_tree(self.private, self.output / "bundle", guard=refuse)
        self.assertFalse(list(self.output.iterdir()))
        self.assertTrue(self.source.exists())

    def test_denied_read_does_not_report_missing_candidate(self):
        with patch.object(evidence, "_file_sha", side_effect=PermissionError):
            with self.assertRaisesRegex(evidence.Blocked, "权限不足"):
                evidence._artifact(self.private, {"path": self.source.name, "sha256": self.digest})

    @unittest.skipUnless(os.name == "nt", "Windows DACL semantics")
    def test_wrong_digest_and_changed_stage_do_not_publish(self):
        dst = self.output / "master.mp4"
        with self.assertRaisesRegex(ValueError, "digest"):
            publish_file(self.source, dst, "0" * 64)
        self.assertFalse(list(self.output.iterdir()))

        def modify():
            next(self.output.glob(".stage-*")).write_bytes(b"changed")
        with self.assertRaisesRegex(ValueError, "changed"):
            publish_file(self.source, dst, self.digest, guard=modify)
        self.assertFalse(list(self.output.iterdir()))

    @unittest.skipUnless(os.name == "nt", "Windows DACL semantics")
    def test_windows_inherits_destination_on_files_and_nested_bundles(self):
        def powershell(code):
            proc = subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command",
                                   "$ErrorActionPreference='Stop'; " + code], cwd=self.output,
                                  capture_output=True, timeout=30)
            self.assertEqual(proc.returncode, 0, proc.stderr)

        # Mark only our disposable output with an inheritable ACE for the current identity.
        powershell("""
        $acl = [IO.Directory]::GetAccessControl([Environment]::CurrentDirectory)
        $sid = [Security.Principal.WindowsIdentity]::GetCurrent().User
        $ace = [Security.AccessControl.FileSystemAccessRule]::new($sid,'ReadAttributes',
                   'ObjectInherit,ContainerInherit','None','Allow')
        $acl.AddAccessRule($ace)
        [IO.Directory]::SetAccessControl([Environment]::CurrentDirectory, $acl)
        """)
        bundle = self.private / "bundle"
        (bundle / "input").mkdir(parents=True)
        for name in ("candidate.mkv", "preview.mp4", "apply.json", "input/voice.wav"):
            (bundle / name).write_bytes(name.encode())
        for name in ("master.mp4", "draft.mp4", "repair.mkv", "upscaled.mp4", "derived.mp4"):
            dst = self.output / name
            publish_file(self.source, dst, self.digest)
            self.assertEqual(dst.read_bytes(), self.source.read_bytes())
            self.assertEqual(dst.stat().st_nlink, 1)
        target = self.output / "layer"
        publish_tree(bundle, target)
        self.assertEqual((target / "input/voice.wav").read_bytes(), b"input/voice.wav")
        with self.assertRaises(FileExistsError):
            publish_tree(bundle, target)
        powershell("""
        $sid = [Security.Principal.WindowsIdentity]::GetCurrent().User
        foreach ($entry in Get-ChildItem -LiteralPath . -Recurse -Force) {
            $acl = $entry.GetAccessControl()
            $matching = $acl.GetAccessRules($false,$true,[Security.Principal.SecurityIdentifier]) |
                Where-Object { $_.IdentityReference -eq $sid -and ($_.FileSystemRights -band 128) }
            if ($acl.AreAccessRulesProtected -or !$matching) {throw $entry.FullName}
        }
        """)
