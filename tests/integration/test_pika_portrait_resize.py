"""Strict frozen portrait source to silent Pika video reference regression."""
import hashlib
import io
import json
import unittest

from PIL import Image
from ai_studio.core.production.pipeline import Blocked, plan_project
from ai_studio.core.production.director_phase import settings, VIDEO_ONLY_FIELDS
from ai_studio.core.comfy.runner import video_dialogue as packet
from ai_studio.core.media.utils import ffmpeg_bin, ffprobe_bin
from tests.integration import test_director_011_delivery as fixtures


@unittest.skipUnless(ffmpeg_bin() and ffprobe_bin(), "requires ffmpeg")
class PortraitResizeTests(unittest.TestCase):
    def test_frozen_original_and_exact_derived_silent_packet(self):
        fx = fixtures.DirectorEndToEnd("test_explicit_pika_visual_only_is_not_swapped_to_pi")
        fx.setUp()
        self.addCleanup(fx.doCleanups)
        source = io.BytesIO()
        Image.new("RGB", (720,1280), "#657f91").save(source, format="PNG")
        fx.png = source
        shot = fx.shot(1) | {"production": {"width": 720, "height": 1280}}
        fx.init("comic", {"title": "Portrait", "h3_backend": "pika_h3_ref2va",
                          "production": {"flow": {"scenes": [{"id": "s", "shot_ids": [1]}]}},
                          "shots": [shot]})
        project = json.loads(fx.path.read_bytes())
        project["production"].update(width=480, height=864)
        project["production"]["director"]["video_workflow"] = "pika-dialogue-take"
        fx.save(project)
        fx.render_stills_then_advance()
        blocked = plan_project(fx.root)
        self.assertEqual(blocked["status"], "blocked")
        project = json.loads(fx.path.read_bytes())
        frames = project["production"]["director"]["frames_id"]
        manifest = fx.root / "output/production/director/frames" / (frames + ".json")
        before = manifest.read_bytes()
        pin = json.loads(before)["selection"][0]["artifact"]
        original_path = fx.root / pin["path"]
        original = original_path.read_bytes()
        project["production"]["director"]["pika_portrait_size"] = [480,864]
        fx.save(project)
        # Portrait resize has only been validated on the explicit lowvram-8
        # graph. The old Sage graph uses int FLOAT ports that Comfy normalizes.
        with self.assertRaisesRegex(Blocked, "portrait resize requires.*lowvram-8"):
            settings(project)
        with self.assertRaisesRegex(Blocked, "portrait resize requires.*lowvram-8"):
            plan_project(fx.root)
        project["production"]["director"]["pika_attention_backend"] = "lowvram-8"
        fx.save(project)
        newer = fx.plan_and_approve()
        route = newer["shots"][0]["route"]
        self.assertEqual(route["director_source"]["sha256"], pin["sha256"])
        self.assertEqual(route["pika_opening_resize"]["source_sha256"], pin["sha256"])
        plan = packet.plan_take(fx.root, 1)
        self.assertEqual([plan["width"], plan["height"]], [480,864])
        self.assertEqual(plan["opening_sha256"], route["pika_opening_resize"]["opening_sha256"])
        self.assertEqual(plan["director"]["source"]["sha256"], pin["sha256"])
        self.assertIsNone(plan["mouth_audio_input"])
        self.assertEqual(manifest.read_bytes(), before)
        self.assertEqual(original_path.read_bytes(), original)
        _, binding = packet.portrait_opening(original, route["director_source"], [480,864])
        self.assertEqual(binding, route["pika_opening_resize"])
        with self.assertRaises(ValueError):
            packet.portrait_opening(original + b"x", route["director_source"], [480,864])
        altered = json.loads(fx.path.read_bytes())
        altered["production"]["kind"] = "mv"
        with self.assertRaises(Exception):
            settings(altered)
        # This setting is video-only, not permission to switch lip-sync routes.
        self.assertIn("pika_portrait_size", VIDEO_ONLY_FIELDS)
        _, compiled, files = packet._build(fx.root, 1)
        self.assertEqual(compiled["template_sha256"], packet._PORTRAIT_LOWVRAM_SHA)
        graph = json.loads(files["graph_api.json"])
        self.assertEqual(graph["16"]["class_type"], "MiniMaxLowVRAMAttention")
        self.assertEqual(graph["16"]["inputs"]["head_chunks"], 8)
        for name in ("frame_rate", "shift_audio", "shift_video"):
            self.assertIs(type(graph["12"]["inputs"][name]), float)
        self.assertIs(type(graph["25"]["inputs"]["strength_model"]), float)
        self.assertEqual(manifest.read_bytes(), before)
        self.assertEqual(original_path.read_bytes(), original)


class FailedPikaRecoveryTests(unittest.TestCase):
    def test_only_exact_error_graph_with_four_numeric_coercions(self):
        from copy import deepcopy
        from ai_studio.core.production.durable import history_state
        from ai_studio.core.asset_tasks.ledger import storage
        g = {
            "7": {"class_type":"SaveVideo","inputs":{"filename_prefix":"production_example"}},
            "12":{"class_type":"MiniMaxH3Director","inputs":{"frame_rate":24,"shift_audio":3,"shift_video":12,"prompt":"fixed"}},
            "16":{"class_type":"MiniMaxH3MemoryEfficientSageAttentionPatch","inputs":{"model":["17",0]}},
            "25":{"class_type":"LoraLoaderModelOnly","inputs":{"strength_model":1}}
        }
        receipt = {"job_id":"original-job","graph_sha256":storage.sha(storage.encoded(g)),
                   "output_node":"7","media_type":"video","output_prefix":"production_example"}
        a = deepcopy(g)
        for node,name in (("12","frame_rate"),("12","shift_audio"),("12","shift_video"),("25","strength_model")):
            a[node]["inputs"][name] = float(a[node]["inputs"][name])
        state = {"status_str":"error","completed":False,"messages":[["execution_error",
                 {"prompt_id":"original-job","node_id":"16","node_type":"MiniMaxH3MemoryEfficientSageAttentionPatch"}]]}
        h = {"prompt":[0,"original-job",a],"status":state,"outputs":{}}
        self.assertEqual(history_state(h,receipt),state)
        variants = [
            lambda x: x["status"].update(status_str="success",completed=True),
            lambda x: x["outputs"].update({"7":{"images":[{}]}}),
            lambda x: x["prompt"].__setitem__(1,"other-job"),
            lambda x: x["prompt"][2]["12"]["inputs"].update(prompt="changed"),
            lambda x: x["prompt"][2]["12"]["inputs"].update(shift_audio=True),
            lambda x: x["prompt"][2]["12"]["inputs"].update(shift_video=13.0),
            lambda x: x["status"]["messages"][0][1].update(node_id="25"),
        ]
        for edit in variants:
            bad = deepcopy(h); edit(bad)
            with self.assertRaises(ValueError):
                history_state(bad,receipt)
