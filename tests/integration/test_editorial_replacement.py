"""Exercise the formal replacement boundary on a frozen comic and real decoded synthetic footage."""
import copy
import json
import unittest

from ai_studio.core.media.utils import ffmpeg_bin, ffprobe_bin, run_ffmpeg
from ai_studio.core.production import editorial_candidates as edit, layer_candidates as layers
from ai_studio.core.production import pipeline as p, visual_review
from tests.integration import test_director_011_delivery as fixture


@unittest.skipUnless(ffmpeg_bin() and ffprobe_bin(), "needs local FFmpeg and ffprobe")
class EditorialReplacement(unittest.TestCase):
    setUp = fixture.DirectorEndToEnd.setUp
    cli = fixture.DirectorEndToEnd.cli
    init = fixture.DirectorEndToEnd.init
    fake = fixture.DirectorEndToEnd.fake
    save = fixture.DirectorEndToEnd.save
    shot = fixture.DirectorEndToEnd.shot
    plan_and_approve = fixture.DirectorEndToEnd.plan_and_approve
    old_video_fixture = fixture.DirectorEndToEnd.old_video_fixture
    render_stills_then_advance = fixture.DirectorEndToEnd.render_stills_then_advance
    render_videos = fixture.DirectorEndToEnd.render_videos

    def make_project(self):
        self.init("comic", {"title": "Editorial", "production": {"flow": {"scenes": [{"id": "hall", "shot_ids": [1]}]}},
                            "shots": [self.shot(1) | {"no_anchor": True, "production": {"dialogue": {"mode": "none"}}}]})
        self.render_stills_then_advance()
        self.plan, targets = self.render_videos()
        self.row, self.parent = self.plan["shots"][0], targets["1"]
        self.pid = self.plan["plan_id"]
        self.native = p._receipts(self.root, self.pid, 1)
        self.sources = self.root/"source"
        self.sources.mkdir(exist_ok=True)
        self.cut = self.sources/"red.mp4"
        self.notes = self.sources/"cut.md"
        self.notes.write_text("An authored synthetic colour edit.", encoding="utf-8")
        self.clip(self.cut)
        self.spec = {"reason": "Replace the padded shot with a negative-colour edit.", "authorization": "Fixture director approves.",
                     "sources": [dict(self.pin(self.notes), role="edit-recipe"),
                                 dict(edit._fields(self.row["route"]["director_source"]), role="source-media")],
                     "artifact": self.pin(self.cut)}

    def clip(self, path, *, frames=96, rate=24, size="320x256", sound=False):
        audio = ["-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo", "-c:a", "aac", "-shortest"] if sound else ["-an"]
        run_ffmpeg(["-v","error","-y", "-f","lavfi","-i",f"testsrc2=size={size}:rate={rate},negate", *audio,
                    "-frames:v",str(frames), "-c:v","libx264","-threads","1","-pix_fmt","yuv420p",path])

    def pin(self, path):
        return {"path": path.relative_to(self.root).as_posix(), "sha256": fixture.bytes_sha(path)}

    def register(self, spec=None, pid=None):
        return edit.register(self.root, 1, self.parent, self.pid if pid is None else pid,
                             self.spec if spec is None else spec)

    def test_real_media_formal_review_and_stale_source(self):
        self.make_project()
        actual = self.register()
        self.assertTrue(actual["manual_review_required"])
        self.assertEqual(self.register(), actual)
        self.assertEqual(actual["layer"]["kind"], "editorial-replacement")
        self.assertEqual(actual["layer"]["retained_frames"], [0, 96])
        self.assertNotIn("job_id", actual)
        self.assertEqual(p._receipts(self.root, self.pid, 1), self.native)
        aid = actual["attempt_id"]
        take = layers.get(self.root, self.plan, self.row, self.native, aid)
        self.assertEqual(take, layers.current_layer(self.native, layers.for_shot(self.root, self.plan, self.row, self.native)))
        compose = ["compose", self.pid, "--selection", json.dumps({"1":aid}), "--destination", "output/editorial-proof.mp4"]
        self.cli(*compose, success=False)
        self.assertIsNone(visual_review.visual_go_proof(self.root, self.plan, self.row, take))
        self.assertEqual(visual_review._binding(self.plan,self.row,take)["generated_frames"], 96)
        self.assertNotIn("spec", visual_review._binding(self.plan,self.row,take)["layer"])
        sha = take["artifact"]["sha256"]
        self.cli("video-visual-review", 1, aid, "--sha256", sha, "--notes", "same", "--independent-notes", "same", success=False)
        self.cli("video-visual-review", 1, aid, "--sha256", sha, "--notes", "Negative-colour bars and highlights move throughout the synthetic edit",
                 "--independent-notes", "Independent check: moving circles keep their inverted colours through the final frame")
        self.assertTrue(visual_review.visual_go_proof(self.root, self.plan, self.row, take))
        layers.check_selected(self.root, self.plan, [take])
        selected = self.cli(*compose)
        self.assertEqual(selected["selection"][0]["layer"], actual["layer"])
        from ai_studio.core.production.director_compose import _check_video
        _check_video(self.root / selected["destination"], 96, (320, 256))
        with self.assertRaises(ValueError):
            layers.get(self.root, self.plan, self.row, self.native+[{"status":"unconfirmed","attempt_id":"b"*32}], aid)
        registry = self.root / layers._directory(self.plan, 1) / (aid+".json")
        old = registry.read_bytes()
        changed = json.loads(old)
        changed["spec"]["authorization"] += " changed"
        registry.write_bytes(p._bytes(changed))
        with self.assertRaises(ValueError):
            layers.get(self.root,self.plan,self.row,self.native,aid)
        registry.write_bytes(old)
        self.notes.write_text("Different version", encoding="utf-8")
        with self.assertRaises(ValueError):
            layers.check_selected(self.root, self.plan, [take])
        self.assertEqual([], layers.for_shot(self.root, self.plan, self.row, self.native))
        self.assertEqual(self.native, p._receipts(self.root,self.pid,1))

    def test_wrong_plan_unsafe_paths_source_receipts_and_media(self):
        self.make_project()
        with self.assertRaises(ValueError):
            self.register(pid="e"*64)
        from unittest.mock import patch
        with patch.object(edit, "same_effect_pending", return_value=[{"status":"submitted"}]):
            with self.assertRaisesRegex(ValueError, "历史"):
                self.register()
        variants = []
        for key in ("reason","authorization"):
            variants.append(self.spec | {key:" "})
        variants += [self.spec | {"sources": self.spec["sources"][1:]}, self.spec | {"sources": self.spec["sources"][:1]},
                     self.spec | {"artifact": self.spec["artifact"] | {"sha256":"0"*64}},
                     self.spec | {"artifact": self.spec["artifact"] | {"path":"../red.mp4"}},
                     self.spec | {"artifact": self.spec["artifact"] | {"path":"source/a:bad.mp4"}}]
        other = copy.deepcopy(self.spec)
        other["sources"][0]["sha256"] = "0"*64
        variants.append(other)
        hist = self.sources/"job.json"
        hist.write_text('{"prompt":[],"status":{"completed":false}}', encoding="utf-8")
        variants.append(self.spec | {"sources":[self.spec["sources"][1], self.pin(hist)|{"role":"job-history"}]})
        for i, variant in enumerate(variants):
            with self.subTest(variant=i), self.assertRaises(ValueError):
                self.register(variant)
        for i, args in enumerate([{"frames":95},{"rate":25},{"sound":True},{"size":"160x128"}]):
            with self.subTest(args=args):
                path = self.sources/f"bad-{i}.mp4"
                self.clip(path, **args)
                with self.assertRaises(ValueError):
                    self.register(self.spec | {"artifact":self.pin(path)})
        self.assertEqual([],layers.for_shot(self.root,self.plan,self.row,self.native))
