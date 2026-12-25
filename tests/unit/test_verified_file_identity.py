"""Regression for Windows path-stat vs handle-stat metadata and real tampering."""
import hashlib
import json
import os
from pathlib import Path
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from ai_studio.core.asset_tasks.ledger import storage
from ai_studio.core.music import storage as music_storage
from ai_studio.core.music import lora
from ai_studio.core.postprocess.evidence import fingerprint
from ai_studio.web.actions import project
from ai_studio.web.reads import paths


class VerifiedFileTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()

    def atomic_replace(self, name, data):
        path = self.root / name
        path.write_bytes(b"old")
        time.sleep(0.02)
        staged = self.root / "staged.tmp"
        staged.write_bytes(data)
        os.replace(staged, path)
        # Force a metadata-only change while preserving content and mtime.
        time.sleep(0.02)
        info = path.stat()
        os.utime(path, ns=(info.st_atime_ns, info.st_mtime_ns))
        return path

    def test_atomic_replacement_shared_readers(self):
        data = b"stable synthetic data"
        self.atomic_replace("sample.wav", data)
        digest = hashlib.sha256(data).hexdigest()
        self.assertEqual(storage.bounded(self.root, "sample.wav", 1024), data)
        # Each strict reader must accept the actual file after an atomic replace.
        with self.subTest(reader="web"):
            self.assertEqual(paths.file_digest(self.root, "sample.wav"), digest)
        with self.subTest(reader="music"):
            music_storage.verify_audio(self.root, "sample.wav", digest)
        with self.subTest(reader="postprocess"):
            self.assertEqual(fingerprint(self.root, "sample.wav"), digest)

    def test_atomic_replacement_lora(self):
        header = json.dumps({"weight": {"dtype": "F32", "shape": [1], "data_offsets": [0, 4]}}).encode()
        raw = len(header).to_bytes(8, "little") + header + b"\0" * 4
        self.atomic_replace("model.safetensors", raw)
        parsed, size, digest = lora._snapshot(self.root, "model.safetensors", full_hash=True)
        self.assertIn("weight", parsed)
        self.assertEqual(size, 4)
        self.assertEqual(digest, hashlib.sha256(raw).hexdigest())

    def test_workbench_atomic_write_returns_updated(self):
        raw = b'{"title":"old"}'
        path = self.root / "project.json"
        path.write_bytes(raw)
        result = project.write_project(self.root, {"title":"old"}, {"title":"new"},
                                       raw, hashlib.sha256(raw).hexdigest())
        self.assertTrue(result["changed"])
        self.assertEqual(result["status"], "updated")
        self.assertEqual(paths.document(self.root, "project.json")[0]["title"], "new")

    def test_post_write_uncertain_is_conflict_not_generic_bad_request(self):
        raw = b'{"title":"old"}'
        path = self.root / "project.json"
        path.write_bytes(raw)
        actual = project.project_bytes
        def read(root):
            if b'"new"' in path.read_bytes():
                raise paths.ReadBoundary("simulated post-replace observation failure")
            return actual(root)
        with patch.object(project, "project_bytes", side_effect=read):
            with self.assertRaisesRegex(project.ActionConflict, "刷新"):
                project.write_project(self.root, {"title":"old"}, {"title":"new"},
                                      raw, hashlib.sha256(raw).hexdigest())
        self.assertEqual(json.loads(path.read_bytes())["title"], "new")

    def test_content_change_during_read_is_rejected(self):
        p = self.root / "data.json"
        p.write_bytes(b'{"a":1}')
        with self.assertRaises((paths.ReadBoundary, OSError)):
            with paths.stream(self.root, "data.json", limit=100) as (stream, _):
                self.assertEqual(stream.read(), b'{"a":1}')
                with p.open("wb") as writer:
                    writer.write(b'{"a":123}')
                    writer.flush()
                    os.fsync(writer.fileno())

    def test_same_length_mutation_with_restored_mtime_is_rejected(self):
        p = self.root / "data.json"
        p.write_bytes(b'{"a":1}')
        original = p.stat()
        with self.assertRaises((paths.ReadBoundary, OSError)):
            with paths.stream(self.root, "data.json", limit=100) as (stream, _):
                self.assertEqual(stream.read(), b'{"a":1}')
                time.sleep(0.025)
                p.write_bytes(b'{"a":2}')
                os.utime(p, ns=(original.st_atime_ns, original.st_mtime_ns))

    def test_replaced_handle_rejected_before_read(self):
        p = self.root / "data.json"
        p.write_bytes(b'abcd')
        other = self.root / "different.json"
        other.write_bytes(b'wxyz')
        original_open = Path.open
        def redirect(path, *args, **kwargs):
            if path == p:
                return original_open(other, *args, **kwargs)
            return original_open(path, *args, **kwargs)
        with patch.object(Path, "open", redirect):
            with self.assertRaisesRegex(ValueError, "changed while opening"):
                storage.bounded(self.root, "data.json", 100)

    def test_wrong_digest_still_rejected(self):
        self.atomic_replace("sample.wav", b"data")
        with self.assertRaises(music_storage.MusicError):
            music_storage.verify_audio(self.root, "sample.wav", "0"*64)

    def test_windows_cross_view_not_same_view_exception(self):
        from ai_studio.core.project import file_identity as identity
        a = dict(st_dev=1, st_ino=2, st_mode=0o100666, st_nlink=1, st_size=7,
                 st_mtime_ns=10, st_ctime_ns=11, st_birthtime_ns=11, st_file_attributes=32)
        before = SimpleNamespace(**a)
        def stat_with(**changes):
            return SimpleNamespace(**(a | changes))
        with patch.object(identity, "_WINDOWS", True):
            self.assertTrue(identity.matches_open_path(before, stat_with(st_ctime_ns=99)))
            self.assertFalse(identity.same_snapshot(before, stat_with(st_ctime_ns=99)))
            for key, val in (("st_ino", 3), ("st_dev", 4), ("st_nlink", 2),
                             ("st_mode", 0o40777), ("st_size", 8), ("st_mtime_ns", 12),
                             ("st_birthtime_ns", 12), ("st_file_attributes", 1024)):
                with self.subTest(field=key):
                    self.assertFalse(identity.matches_open_path(before, stat_with(**{key: val})))
        with patch.object(identity, "_WINDOWS", False):
            self.assertFalse(identity.matches_open_path(before, stat_with(st_ctime_ns=99)))
