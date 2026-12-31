"""Native and adapted 480x864 MV use the pinned silent Pika low-VRAM route."""
import hashlib
import io
import json
import unittest

from PIL import Image
from ai_studio.core.production import pipeline, director_phase, director_take
from ai_studio.core.comfy.runner import video_dialogue as packet
from ai_studio.core.media.utils import ffmpeg_bin, ffprobe_bin, run_ffmpeg
from ai_studio.core.music_timeline import plan_timeline, approve_timeline
from tests.integration import test_director_011_delivery as fixtures


@unittest.skipUnless(ffmpeg_bin() and ffprobe_bin(), "requires ffmpeg")
class MVPortraitTests(unittest.TestCase):
    def test_portrait_template_rejects_mouth_guided_takes_for_both_formats(self):
        for mode in ("singing", "dialogue"):
            plan = dict(template_sha256=packet._PORTRAIT_LOWVRAM_SHA, director={},
                        width=480, height=864, mode=mode)
            with self.subTest(mode=mode), self.assertRaisesRegex(ValueError, "silent/voiceover MV or comic"):
                packet._graph(plan, "id", "image", "audio", "motion")

    def _fixture(self, source_size):
        fx = fixtures.DirectorEndToEnd("test_explicit_pika_visual_only_is_not_swapped_to_pi")
        fx.setUp()
        self.addCleanup(fx.doCleanups)
        fx.png = io.BytesIO()
        Image.new("RGB", source_size, "#8199cf").save(fx.png, format="PNG")
        shot = fx.shot(1) | {"production": dict(zip(("width", "height"), source_size))}
        fx.init("mv", {"title": "Portrait", "h3_backend": "pika_h3_ref2va",
                       "music": {"lyrics": "[Instrumental]", "duration": 4},
                       "production": {"flow": {"sections": [{"id": "a", "start_seconds": 0, "end_seconds": 4}]}},
                       "shots": [shot]})
        doc = json.loads(fx.path.read_bytes())
        doc["production"].update(width=480, height=864)
        doc["delivery_size"] = [1080, 1920]
        fx.save(doc)
        fx.audio("music.wav", 4, mode="instrumental")
        approve_timeline(fx.root, plan_timeline(fx.root)["timeline_id"])
        fx.render_stills_then_advance()
        return fx, json.loads(fx.path.read_bytes())

    def _verify(self, fx, doc, *, resize):
        spec = doc["production"]["director"]
        spec["pika_attention_backend"] = "lowvram-8"
        if resize:
            spec["pika_portrait_size"] = [480, 864]
        fx.save(doc)
        self.assertEqual(director_phase.settings(doc), spec)
        plan = fx.plan_and_approve()
        route = plan["shots"][0]["route"]
        self.assertEqual(route["workflow_sha256"], packet._PORTRAIT_LOWVRAM_SHA)
        self.assertEqual(route["timing"]["fps"], 24)
        self.assertEqual(route["timing"]["frames"], 96)
        manifest = fx.root / "output/production/director/frames" / (spec["frames_id"] + ".json")
        pinned = manifest.read_bytes()
        source = route["director_source"]
        orig = (fx.root / source["path"]).read_bytes()
        self.assertEqual(hashlib.sha256(orig).hexdigest(), source["sha256"])
        _, take, files = packet._build(fx.root, 1)
        self.assertEqual((take["width"], take["height"], take["fps"]), (480, 864, 24))
        self.assertEqual(take["render_frames"], route["render_frames"])
        self.assertEqual(take["director"]["source"]["sha256"], source["sha256"])
        self.assertIsNone(take["mouth_audio_input"])
        self.assertIsNone(take["finish_audio_input"])
        if resize:
            self.assertEqual(take["opening_sha256"], route["pika_opening_resize"]["opening_sha256"])
            self.assertEqual(route["pika_opening_resize"]["source_sha256"], source["sha256"])
        else:
            self.assertNotIn("pika_opening_resize", route)
            self.assertEqual(take["opening_sha256"], source["sha256"])
        graph = json.loads(files["graph_api.json"])
        self.assertEqual(graph["16"]["class_type"], "MiniMaxLowVRAMAttention")
        self.assertEqual(graph["16"]["inputs"], {"model": ["17", 0], "head_chunks": 8})
        self.assertEqual(graph["12"]["inputs"]["model"], ["16", 0])
        timeline = json.loads(graph["12"]["inputs"]["timeline_data"])
        self.assertEqual((timeline["width"], timeline["height"], timeline["frameRate"]), (480, 864, 24))
        self.assertEqual(timeline["totalFrames"], take["render_frames"])
        self.assertEqual(timeline["output"]["audioMode"], "mute")
        self.assertNotIn("audio", graph["6"]["inputs"])
        self.assertEqual(graph["7"]["inputs"]["video"], ["6", 0])
        self.assertEqual(hashlib.sha256(files["graph_api.json"]).hexdigest(), take["graph_sha256"])
        live = json.loads(packet.director_execution_graph(files, capabilities=fixtures._caps(
            json.loads(packet._PORTRAIT_LOWVRAM.read_bytes()))))
        self.assertEqual(live["16"], graph["16"])
        # Verify the formal candidate gate against actual decoded fixture media.
        movie = fx.root / "native.mp4"
        run_ffmpeg(["-v", "error", "-y", "-f", "lavfi", "-i", "color=c=blue:s=480x864:r=24",
                    "-frames:v", str(take["render_frames"]), "-an", "-c:v", "libx264",
                    "-threads", "1", "-pix_fmt", "yuv420p", movie])
        director_take.verify_picture(movie, plan["shots"][0])
        wrong = fx.root / "landscape.mp4"
        run_ffmpeg(["-v", "error", "-y", "-f", "lavfi", "-i", "color=c=blue:s=864x480:r=24",
                    "-frames:v", str(take["render_frames"]), "-an", "-c:v", "libx264",
                    "-threads", "1", "-pix_fmt", "yuv420p", wrong])
        with self.assertRaises(ValueError):
            director_take.verify_picture(wrong, plan["shots"][0])
        self.assertEqual(manifest.read_bytes(), pinned)
        self.assertEqual((fx.root / source["path"]).read_bytes(), orig)

    def test_native_480x864_mv_keeps_frozen_source_and_uses_pinned_lowvram(self):
        fx, doc = self._fixture((480, 864))
        self._verify(fx, doc, resize=False)

    def test_equivalent_portrait_mv_can_derive_480x864_from_frozen_still(self):
        fx, doc = self._fixture((864, 1536))
        spec = doc["production"]["director"]
        spec["pika_attention_backend"] = "lowvram-8"
        fx.save(doc)
        self.assertEqual(pipeline.plan_project(fx.root)["status"], "blocked")
        self._verify(fx, doc, resize=True)

    def test_portrait_settings_reject_nonmatching_size_or_missing_explicit_backend(self):
        fx, doc = self._fixture((480, 864))
        spec = doc["production"]["director"]
        spec["pika_portrait_size"] = [480, 864]
        with self.assertRaises(pipeline.Blocked):
            director_phase.settings(doc)
        spec["pika_attention_backend"] = "lowvram-8"
        spec["pika_portrait_size"] = [864, 480]
        with self.assertRaises(pipeline.Blocked):
            director_phase.settings(doc)
        spec["pika_portrait_size"] = [480, 864]
        doc["production"]["width"] = 864
        with self.assertRaises(pipeline.Blocked):
            director_phase.settings(doc)
