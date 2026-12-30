"""Read-only preflight and FFV1 tests on synthetic silent color frames."""
import importlib
import json
import subprocess
import tempfile
import unittest
from pathlib import Path

from PIL import Image

from ai_studio.core.media.utils import ffmpeg_bin, ffprobe_bin
from ai_studio.core.production.qc import sha256_file
from tests.link_fixtures import linked_path


@unittest.skipUnless(ffmpeg_bin() and ffprobe_bin(), "requires local FFmpeg and ffprobe")
class MouthRepairTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.original = self.root / "output" / "production" / "candidates" / "1" / ("b" * 32) / "candidate.mkv"
        self.original.parent.mkdir(parents=True)
        self.patch = self.root / "patch.mkv"
        self.mask = self.root / "mouth.png"
        self._clip(self.original, (12, 34, 56))
        self._clip(self.patch, (235, 218, 197))
        matte = Image.new("L", (32, 32))
        matte.paste(255, (12, 14, 18, 19))
        matte.paste(128, (12, 14, 13, 15))
        matte.save(self.mask)
        self.candidate = {
            "status": "rendered", "shot_id": 1, "attempt_id": "a" * 32, "render_id": "b" * 32,
            "plan_id": "c" * 64, "route_id": "d" * 64,
            "artifact": {**self._pin(self.original), "kind": "video"},
        }
        self.candidate["artifact"].pop("approved")
        self.patch_pin = self._pin(self.patch)
        self.mask_pin = self._pin(self.mask)
        self.assertIsNotNone(importlib.util.find_spec("ai_studio.core.production.mouth_repair"), "mouth repair implementation missing")
        self.repair = importlib.import_module("ai_studio.core.production.mouth_repair")

    def _pin(self, path):
        return {"path": path.relative_to(self.root).as_posix(), "sha256": sha256_file(path), "approved": True}

    def _clip(self, path, rgb, *, size="32x32", fps="24", count=4):
        width, height = map(int, size.split("x"))
        # No audio input, stream, or generation; these are only color test pixels.
        raw = bytes(rgb) * (width * height * count)
        subprocess.run([ffmpeg_bin(), "-v", "error", "-f", "rawvideo", "-pix_fmt", "rgb24",
                        "-video_size", size, "-framerate", fps, "-i", "pipe:0", "-an",
                        "-c:v", "ffv1", "-pix_fmt", "bgr0", "-threads", "1", "-y", str(path)],
                       input=raw, capture_output=True, check=True, timeout=15)

    def _read(self, path):
        return subprocess.run([ffmpeg_bin(), "-v", "error", "-i", str(path), "-an", "-pix_fmt", "rgb24",
                               "-threads", "1", "-f", "rawvideo", "pipe:1"],
                              capture_output=True, check=True, timeout=15).stdout

    def _plan(self, **kwargs):
        return self.repair.plan_mouth_repair(self.root, self.candidate, self.patch_pin, self.mask_pin,
                                             **({"start_frame": 1, "end_frame": 3} | kwargs))

    def _apply(self, **kwargs):
        return self.repair.apply_mouth_repair(self.root, self.candidate, self.patch_pin, self.mask_pin,
                                              **({"start_frame": 1, "end_frame": 3} | kwargs))

    def test_plan_is_deterministic_readonly_and_bounds_frames(self):
        files = {p for p in self.root.rglob("*")}
        result = self._plan()
        self.assertEqual("ready", result["status"], result)
        self.assertEqual(result, self._plan())
        self.assertEqual(files, {p for p in self.root.rglob("*")})
        self.assertNotEqual(result["repair_id"], self._plan(start_frame=0)["repair_id"])
        self.assertEqual("blocked", self._plan(start_frame=2, end_frame=2)["status"])
        self.assertEqual("blocked", self._plan(end_frame=5)["status"])
        self.assertEqual("blocked", self._plan(start_frame=True)["status"])
        self.assertEqual("blocked", self._plan(end_frame=None)["status"])

    def test_lossless_composite_preserves_every_pixel_outside_region_and_interval(self):
        plan = self._plan()
        self.assertEqual("ready", plan["status"], plan)
        original_hash, patch_hash, mask_hash = map(sha256_file, (self.original, self.patch, self.mask))
        result = self._apply(expected_repair_id=plan["repair_id"])
        self.assertEqual("ready", result["status"], result)
        out = self.root / result["artifact"]["path"]
        self.assertTrue(out.is_file())
        self.assertEqual(sha256_file(out), result["artifact"]["sha256"])
        with Image.open(self.mask) as loaded:
            matte = loaded.copy()
        base = Image.new("RGB", (32, 32), (12, 34, 56))
        fixed = Image.new("RGB", (32, 32), (235, 218, 197))
        composite = Image.composite(fixed, base, matte).tobytes()
        self.assertEqual(self._read(out), base.tobytes() + composite * 2 + base.tobytes())
        self.assertEqual(self._read(self.original), base.tobytes() * 4)
        streams = json.loads(subprocess.check_output([ffprobe_bin(), "-v", "error", "-show_entries",
                             "stream=codec_type,codec_name", "-of", "json", str(out)]))["streams"]
        self.assertEqual([{"codec_name": "ffv1", "codec_type": "video"}], streams)
        self.assertEqual(self._apply(expected_repair_id=plan["repair_id"])["status"], "blocked")
        self.assertEqual([original_hash, patch_hash, mask_hash], list(map(sha256_file, (self.original, self.patch, self.mask))))

    def test_rejects_missing_approval_stale_input_and_stale_repair_id(self):
        valid = self._plan()
        self.patch_pin["approved"] = False
        self.assertEqual("blocked", self._plan()["status"])
        self.patch_pin["approved"] = True
        self.assertEqual("blocked", self._apply(expected_repair_id="e" * 64)["status"])
        self._clip(self.patch, (235, 2, 197))
        self.assertEqual("blocked", self._apply(expected_repair_id=valid["repair_id"])["status"])
        self.assertFalse((self.root / "output" / "production" / "mouth_repairs").exists())

    def test_rejects_wrong_dimensions_rate_count_and_path(self):
        for case in ({"size": "16x32"}, {"fps": "30"}, {"count": 3}):
            with self.subTest(case=case):
                self._clip(self.patch, (235, 218, 197), **case)
                self.patch_pin = self._pin(self.patch)
                self.assertEqual("blocked", self._plan()["status"])
        self.patch_pin["path"] = "../patch.mkv"
        self.assertEqual("blocked", self._plan()["status"])

    def test_rejects_empty_or_overbroad_mask(self):
        for level in (0, 255):
            with self.subTest(level=level):
                Image.new("L", (32, 32), level).save(self.mask)
                self.mask_pin = self._pin(self.mask)
                self.assertEqual("blocked", self._plan()["status"])

    def test_same_candidate_cannot_be_used_as_patch(self):
        self.patch_pin = self._pin(self.original)
        self.assertEqual("blocked", self._plan()["status"])

    def test_rejects_in_project_symlink(self):
        source = self.root / "clips" / "patch.mkv"
        source.parent.mkdir()
        source.write_bytes(self.patch.read_bytes())
        alias = linked_path(self.root / "alias.mkv", source)
        self.patch_pin["path"] = alias.relative_to(self.root).as_posix()
        self.assertEqual("blocked", self._plan()["status"])


    def test_callback_revocation_prevents_publication(self):
        plan = self._plan()
        calls = []
        def approval():
            calls.append(True)
            return len(calls) == 1
        result = self._apply(expected_repair_id=plan["repair_id"], validate_current=approval)
        self.assertEqual("blocked", result["status"], result)
        self.assertEqual(2, len(calls))
        self.assertFalse((self.root / "output" / "production" / "mouth_repairs").exists())
        self.assertFalse(list(self.root.glob(".mouth-repair-*")))

    def test_patch_revoked_during_last_check_prevents_publication(self):
        plan = self._plan()
        calls = []
        def approval():
            calls.append(True)
            if len(calls) == 2:
                self.patch_pin["approved"] = False
        result = self._apply(expected_repair_id=plan["repair_id"], validate_current=approval)
        self.assertEqual("blocked", result["status"], result)
        self.assertFalse((self.root / "output" / "production" / "mouth_repairs").exists())

    def test_patch_bytes_changed_at_last_check_prevents_publication(self):
        plan = self._plan()
        calls = []
        def approval():
            calls.append(True)
            if len(calls) == 2:
                self._clip(self.patch, (35, 24, 7))
        result = self._apply(expected_repair_id=plan["repair_id"], validate_current=approval)
        self.assertEqual("blocked", result["status"], result)
        self.assertFalse((self.root / "output" / "production" / "mouth_repairs").exists())

    def test_windows_relative_path_normalizes_identically(self):
        moved = self.root / "assets" / "补丁.mkv"
        moved.parent.mkdir()
        self.patch.rename(moved)
        self.patch_pin["path"] = r"assets\补丁.mkv"
        plan = self._plan()
        self.assertEqual("ready", plan["status"], plan)
        result = self._apply(expected_repair_id=plan["repair_id"])
        self.assertEqual("ready", result["status"], result)

    def test_mask_with_unapplied_orientation_blocks(self):
        with Image.open(self.mask) as image:
            raw = image.copy()
        exif = Image.Exif()
        exif[274] = 6
        raw.save(self.mask, exif=exif)
        self.mask_pin = self._pin(self.mask)
        self.assertEqual("blocked", self._plan()["status"])

    def test_silent_patch_preflight_rejects_audio_stream_without_decoding_it(self):
        from unittest.mock import patch
        stream = {"codec_type": "video"}
        audio = {"codec_type": "audio"}
        captured = json.dumps({"streams": [stream, audio]}).encode()
        with patch.object(self.repair, "_run", return_value=captured) as mock:
            with self.assertRaisesRegex(ValueError, "无音轨"):
                self.repair._probe(self.patch, silent=True)
            self.assertEqual(1, mock.call_count)

    def test_never_publish_when_no_pixels_in_requested_region_change(self):
        self._clip(self.patch, (12, 34, 56))
        self.patch_pin = self._pin(self.patch)
        plan = self._plan()
        self.assertEqual("ready", plan["status"], plan)
        outcome = self._apply(expected_repair_id=plan["repair_id"])
        self.assertEqual("blocked", outcome["status"], outcome)
        self.assertFalse((self.root / "output" / "production" / "mouth_repairs").exists())


    def test_cli_authenticates_review_and_publishes_verified_silent_candidate(self):
        import contextlib
        import hashlib
        import io
        from ai_studio.cli.production import main
        from ai_studio.core.production.pipeline import _bytes

        starter = self.root / "start.png"
        Image.new("RGB", (32, 32), (12, 34, 56)).save(starter)
        graph = self.root / "fixture.json"
        graph.write_text(json.dumps({
            "1": {"class_type": "LoadImage", "inputs": {"image": "start.png"}},
            "2": {"class_type": "CreateVideo", "inputs": {"images": ["1", 0], "fps": 24}},
            "3": {"class_type": "SaveVideo", "inputs": {"video": ["2", 0], "filename_prefix": "fixture"}},
        }), encoding="utf-8")
        plan_spec = {"production": {"enabled": True, "kind": "mv", "fps": 24, "width": 32, "height": 32,
            "workflows": {"fixture": {"version": "fixture", "sha256": sha256_file(graph), "path": graph.name,
                "bindings": {"source": {"node": "1", "input": "image"}},
                "output": {"node": "3", "key": "videos", "media_type": "video"}}}},
            "shots": [{"shot_id": 1, "duration": 4/24, "production": {"workflow": "fixture",
                "assets": {"storyboard_frame": self._pin(starter)}}}]}
        (self.root / "project.json").write_text(json.dumps(plan_spec), encoding="utf-8")

        def invoke(*args):
            data = io.StringIO()
            with contextlib.redirect_stdout(data):
                rc = main([str(self.root), *map(str, args)])
            return rc, json.loads(data.getvalue())

        rc, plan = invoke("plan")
        self.assertEqual(0, rc, plan)
        pid = plan["plan_id"]
        self.candidate.update(plan_id=pid, route_id=plan["shots"][0]["route"]["route_id"], started_ns=1)
        aid = self.candidate["attempt_id"]
        receipts = self.root / "output" / "production" / "attempts" / pid / "1" / aid
        receipts.mkdir(parents=True)
        (receipts / "started.json").write_bytes(_bytes(self.candidate | {"status": "running"}))
        (receipts / "result.json").write_bytes(_bytes({
            "receipt": self.candidate, "sha256": hashlib.sha256(_bytes(self.candidate)).hexdigest(),
        }))
        args = ("--patch", json.dumps(self.patch_pin), "--mask", json.dumps(self.mask_pin),
                "--start-frame", 1, "--end-frame", 3)
        self.assertEqual(2, invoke("mouth-repair-plan", 1, aid, *args)[0])
        self.assertEqual(0, invoke("review", pid)[0])
        self.assertEqual(0, invoke("approve", pid)[0])
        rc, recipe = invoke("mouth-repair-plan", 1, aid, *args)
        self.assertEqual(0, rc, recipe)
        self.assertFalse((self.root / "output" / "production" / "mouth_repairs").exists())
        rc, output = invoke("mouth-repair-apply", 1, aid, recipe["repair_id"], *args)
        self.assertEqual(0, rc, output)
        self.assertEqual(0, output["verification"]["audio_streams"])
        self.assertEqual("unchanged", output["verification"]["outside_mask"])


    def test_revocation_during_final_input_hash_prevents_publication(self):
        from unittest.mock import patch
        recipe = self._plan()
        original = self.repair._pinned
        allowed = True
        mask_checks = 0

        def revoke_after_last_hash(root, spec, **kwargs):
            nonlocal allowed, mask_checks
            result = original(root, spec, **kwargs)
            if spec is self.mask_pin:
                mask_checks += 1
                if mask_checks == 2:
                    allowed = False
            return result

        with patch.object(self.repair, "_pinned", side_effect=revoke_after_last_hash):
            outcome = self._apply(expected_repair_id=recipe["repair_id"], validate_current=lambda: allowed)
        self.assertEqual("blocked", outcome["status"], outcome)
        self.assertFalse((self.root / "output" / "production" / "mouth_repairs").exists())

    def test_revocation_during_output_directory_preparation_prevents_publication(self):
        from unittest.mock import patch
        recipe = self._plan()
        original = self.repair._checked
        allowed = True

        def revoke_when_prepared(path):
            nonlocal allowed
            info = original(path)
            if path.name == recipe["repair_id"]:
                allowed = False
            return info

        with patch.object(self.repair, "_checked", side_effect=revoke_when_prepared):
            outcome = self._apply(expected_repair_id=recipe["repair_id"], validate_current=lambda: allowed)
        self.assertEqual("blocked", outcome["status"], outcome)
        self.assertFalse((self.root / "output" / "production" / "mouth_repairs").exists())

    def test_source_mutation_in_last_publication_callback_prevents_output(self):
        recipe = self._plan()
        directory = self.root / "output" / "production" / "mouth_repairs" / "1" / recipe["repair_id"]

        def mutate_on_publication():
            if directory.is_dir():
                self._clip(self.patch, (35, 24, 7))
            return True

        outcome = self._apply(expected_repair_id=recipe["repair_id"], validate_current=mutate_on_publication)
        self.assertEqual("blocked", outcome["status"], outcome)
        self.assertFalse(directory.exists())
