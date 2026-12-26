import json
import unittest
from unittest.mock import patch
from tests.integration import test_director_011_delivery as fixtures
from ai_studio.core.production import pipeline, director_phase
from ai_studio.core.comfy.runner import video_dialogue as packet
from ai_studio.core.music_timeline import plan_timeline,approve_timeline


class PikaLowVRAMTests(unittest.TestCase):
    setUp=fixtures.DirectorEndToEnd.setUp
    cli=fixtures.DirectorEndToEnd.cli
    save=fixtures.DirectorEndToEnd.save
    shot=fixtures.DirectorEndToEnd.shot
    init=fixtures.DirectorEndToEnd.init
    audio=fixtures.DirectorEndToEnd.audio
    fake=fixtures.DirectorEndToEnd.fake
    plan_and_approve=fixtures.DirectorEndToEnd.plan_and_approve

    def test_explicit_video_only_fallback_preserves_approved_still_source_and_pins_new_graph(self):
        self.init("mv",{"title":"Pika fallback","h3_backend":"pika_h3_ref2va","music":{"lyrics":"[Instrumental]","duration":4},
                        "production":{"flow":{"sections":[{"id":"a","start_seconds":0,"end_seconds":4}]}},"shots":[self.shot(1)]})
        self.audio("music.wav",4,mode="instrumental")
        timeline=plan_timeline(self.root); approve_timeline(self.root,timeline["timeline_id"])
        old=self.plan_and_approve()
        old_source=self.fake("workflows/production_zimage_t2i_api.json")
        with patch("ai_studio.core.production.routing.LocalVisualClient",return_value=old_source):
            receipt=self.cli("render",1,old["plan_id"])
        self.cli("advance",old["plan_id"],"--selection",fixtures.dump({"1":receipt["attempt_id"]}))
        video=self.plan_and_approve(); base_route=video["shots"][0]["route"]
        before=json.loads(self.path.read_bytes()); raw=self.path.read_bytes()
        with patch.object(pipeline,"_context",wraps=pipeline._context) as build_context:
            _,old_packet,old_files=packet._build(self.root,1)
        self.assertEqual(build_context.call_count,1)
        self.assertTrue(build_context.call_args.kwargs.get("_reuse_asset_snapshot"))
        old_graph=json.loads(old_files["graph_api.json"])
        self.assertEqual(old_graph["16"]["class_type"],"MiniMaxH3MemoryEfficientSageAttentionPatch")
        before["production"]["director"]["pika_attention_backend"]="lowvram-8"
        self.save(before)
        new=self.cli("plan"); row=new["shots"][0]["route"]
        self.assertEqual(new["status"],"ready")
        self.assertNotEqual(new["plan_id"],video["plan_id"]);self.assertNotEqual(row["route_id"],base_route["route_id"])
        self.assertNotEqual(row["workflow_sha256"],base_route["workflow_sha256"])
        self.assertEqual(row["director_source"],base_route["director_source"])
        self.assertEqual(row["timing"],base_route["timing"])
        self.assertEqual(new["director_storyboard"],video["director_storyboard"])
        with self.assertRaises((ValueError,RuntimeError,OSError)):
            packet.plan_take(self.root,1)  # old video approval cannot authorize changed graph
        self.plan_and_approve()
        _,fresh,files=packet._build(self.root,1)
        graph=json.loads(files["graph_api.json"])
        self.assertEqual(graph["16"]["class_type"],"MiniMaxLowVRAMAttention")
        self.assertEqual(graph["16"]["inputs"],{"model":["17",0],"head_chunks":8})
        self.assertEqual(graph["17"]["inputs"]["sage_attention"],"disabled")
        self.assertEqual(graph["12"]["inputs"]["model"],["16",0])
        self.assertEqual(fresh["template_sha256"],row["workflow_sha256"])
        live=json.loads(packet.director_execution_graph(files,capabilities=fixtures._caps(json.loads(packet._LANDSCAPE_LOWVRAM.read_bytes()))))
        self.assertEqual(live["16"]["inputs"],{"model":["17",0],"head_chunks":8})
        self.assertEqual(live["17"]["inputs"]["sage_attention"],"disabled")
        bad_caps=fixtures._caps(json.loads(packet._LANDSCAPE_LOWVRAM.read_bytes()))
        bad_caps["MiniMaxLowVRAMAttention"]["input"]["optional"].pop("head_chunks")
        with self.assertRaises((ValueError,RuntimeError)):
            packet.director_execution_graph(files,capabilities=bad_caps)
        edited=json.loads(packet._LANDSCAPE_LOWVRAM.read_bytes());edited["16"]["inputs"]["head_chunks"]=4
        tampered=self.root/"tampered-lowvram.json";tampered.write_text(json.dumps(edited),encoding="utf8")
        with patch.object(packet,"_LANDSCAPE_LOWVRAM",tampered):
            with self.assertRaises(ValueError): packet._build(self.root,1)

        self.assertNotIn("MiniMaxH3MemoryEfficientSageAttentionPatch",{n["class_type"] for n in live.values()})
        self.assertEqual(fresh["opening_sha256"],old_packet["opening_sha256"])
        self.assertEqual(fresh["render_frames"],old_packet["render_frames"])
        for key in ("seed","cache_name"): old_graph["12"]["inputs"].pop(key); graph["12"]["inputs"].pop(key)
        old_graph["7"]["inputs"].pop("filename_prefix");graph["7"]["inputs"].pop("filename_prefix")
        old_graph.pop("16");graph.pop("16");self.assertEqual(old_graph,graph)
        before["production"]["director"]["pika_attention_backend"]="unknown"; self.save(before)
        self.cli("plan",success=False)
        before["production"]["director"]["pika_attention_backend"]="lowvram-8";before["title"]="changed unrelated authored data";self.save(before)
        self.cli("plan",success=False)
        self.path.write_bytes(raw)
        self.assertEqual(pipeline.plan_project(self.root),video)
        valid=json.loads(raw);valid["production"]["director"]["pika_attention_backend"]="lowvram-8";self.save(valid)
        director_phase.reopen(self.root,fixtures.bytes_sha(self.path))
        reverted=json.loads(self.path.read_bytes())
        self.assertNotIn("pika_attention_backend",reverted["production"]["director"])
        self.assertEqual(director_phase.settings(reverted)["phase"],"stills")
        reverted["production"]["director"]["pika_attention_backend"]="lowvram-8";self.save(reverted)
        self.cli("plan",success=False)
