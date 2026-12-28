"""Real project binding and media decode, synthetic inference only."""
import json
import unittest
from unittest.mock import patch
from PIL import Image, ImageDraw

from ai_studio.core.media.utils import ffmpeg_bin, ffprobe_bin, run_ffmpeg
from ai_studio.core.production import director_compose
from tests.integration import test_director_011_delivery as fixture


@unittest.skipUnless(ffmpeg_bin() and ffprobe_bin(), "needs FFmpeg")
class Editorial(unittest.TestCase):
    setUp = fixture.DirectorEndToEnd.setUp
    cli = fixture.DirectorEndToEnd.cli
    init = fixture.DirectorEndToEnd.init
    fake = fixture.DirectorEndToEnd.fake
    save = fixture.DirectorEndToEnd.save
    shot = fixture.DirectorEndToEnd.shot
    audio = fixture.DirectorEndToEnd.audio
    plan_and_approve = fixture.DirectorEndToEnd.plan_and_approve
    old_video_fixture = fixture.DirectorEndToEnd.old_video_fixture
    render_videos = fixture.DirectorEndToEnd.render_videos

    def test_approved_draft_episode_and_layer(self):
        wav = self.audio("voice.wav", 5)
        dialogue = {"mode": "voiceover", "speaker": "narrator", "mouth_visible": False,
                    "audio": {"path": wav.name, "sha256": fixture.bytes_sha(wav), "offset_seconds": 0.5,
                              "duration_seconds": 2, "approved": True},
                    "windows": [{"start_seconds": .25, "end_seconds": 1.5}]}
        first = self.shot(1) | {"narration": "门开了", "no_anchor": True,
                 "production": {"dialogue": dialogue, "drama": {"group": "hall", "exit": {"door": "open"}}}}
        second = self.shot(2) | {"no_anchor": True, "production": {"dialogue": {"mode": "none"},
                                            "drama": {"group": "hall", "entry": {"door": "closed"}}}}
        self.init("comic", {"title": "Comic", "production": {"flow": {"scenes": [
            {"id": "hall", "shot_ids": [1, 2]}]}}, "shots": [first, second]})
        bad = self.cli("plan", success=False)
        self.assertEqual(bad["drama_review"]["findings"][0]["code"], "continuity_jump")
        self.assertEqual(bad["shots"][1]["status"], "blocked")
        doc = json.loads(self.path.read_bytes())
        doc["shots"][1]["production"]["drama"]["entry"]["door"] = "open"
        self.save(doc)
        plan = self.plan_and_approve()
        pid = plan["plan_id"]
        service = self.fake("workflows/production_zimage_t2i_api.json")
        with patch("ai_studio.core.production.routing.LocalVisualClient", return_value=service):
            selected = {str(i): self.cli("render", i, pid)["attempt_id"] for i in (1, 2)}
        self.assertIn("door: open", json.dumps(service.jobs[1]))
        before = self.path.read_bytes()
        self.cli("animatic", pid, "--selection", "{}", success=False)
        draft = self.cli("animatic", pid, "--selection", json.dumps(selected))
        director_compose._check_video(self.root / draft["path"], 192, (320, 256), sound=8)
        self.assertIn("门开了", (self.root / draft["subtitles"]).read_text())
        self.cli("animatic", pid, "--selection", json.dumps(selected), success=False)
        self.assertEqual(before, self.path.read_bytes())
        self.cli("advance", pid, "--selection", json.dumps(selected))
        plan, targets = self.render_videos()
        pid = plan["plan_id"]
        self.cli("animatic", pid, "--selection", json.dumps(targets), success=False)
        frozen = self.cli("animatic", pid, "--selection", json.dumps(selected))
        self.assertEqual(frozen["frames"], draft["frames"])
        self.assertEqual(frozen["sha256"], draft["sha256"])
        report = self.cli("episode-qc", pid, "--selection", json.dumps(targets), success=False)
        self.assertEqual(report["status"], "needs_review", report)
        self.assertEqual(len(report["scenes"]), 1)
        shots = report["scenes"][0]["shots"]
        self.assertEqual(shots[1]["visual"]["transition"]["previous"]["sha256"],
                         shots[0]["visual"]["candidate"]["sha256"])
        self.assertAlmostEqual(shots[1]["visual"]["transition"]["previous_time_seconds"], 95/24, places=5)
        self.assertLess(max(shots[0]["visual"]["sampling"]["timestamps_seconds"]), 4)
        self.assertIsNone(shots[0]["lip_sync"])
        # Partial review is explicit, not a replacement for full episode/compose selection.
        part = {"2": targets["2"]}
        self.cli("episode-qc", pid, "--selection", json.dumps(part), success=False)
        partial = self.cli("episode-qc", pid, "--selection", json.dumps(part), "--partial", success=False)
        self.assertEqual(partial["status"], "needs_review", partial)
        self.assertEqual(partial["coverage"], {"reviewed_shot_ids": [2], "pending_shot_ids": [1],
                                               "reviewed_frames": 96, "total_frames": 192,
                                               "complete": False})
        self.assertEqual(partial["scenes"][0]["start_frame"], 96)
        self.assertNotIn("transition", partial["scenes"][0]["shots"][0]["visual"])
        self.assertEqual(self.cli("episode-qc", pid, "--selection", "{}", "--partial",
                                  success=False)["status"], "blocked")
        self.assertEqual(self.cli("episode-qc", pid, "--selection", json.dumps({"99": targets["2"]}),
                                  "--partial", success=False)["status"], "blocked")
        self.assertTrue(report["coverage"]["complete"])
        self.cli("episode-qc", pid, "--selection", json.dumps(targets),
                 "--mouth", '{"2":{"roi":{}}}', success=False)
        plate, mask = self.root / "plate.mp4", self.root / "mask.png"
        run_ffmpeg(["-v", "error", "-f", "lavfi", "-i", "color=yellow:s=320x256:r=24",
                    "-frames:v", str(plan["shots"][0]["route"]["render_frames"]), "-an",
                    "-c:v", "libx264", "-threads", "1", "-pix_fmt", "yuv420p", plate])
        matte = Image.new("L", (320, 256))
        ImageDraw.Draw(matte).rectangle((0, 0, 119, 200), fill=255)
        matte.save(mask)
        def pin(path):
            return json.dumps({"path": path.name, "approved": True, "sha256": fixture.bytes_sha(path)})
        args = [1, targets["1"], "--overlay", pin(plate), "--mask", pin(mask),
                "--start-frame", 4, "--end-frame", 32]
        recipe = self.cli("layer-plan", *args)
        self.assertEqual(recipe["mask_bbox"], [0, 0, 120, 201])
        self.cli("layer-apply", *args[:2], "0"*64, *args[2:], success=False)
        copy = self.cli("layer-apply", *args[:2], recipe["layer_id"], *args[2:])
        self.assertFalse(copy["promoted"])
        self.assertTrue((self.root / copy["artifact"]["path"]).is_file())
        self.cli("layer-apply", *args[:2], recipe["layer_id"], *args[2:], success=False)
        mask.write_bytes(b"stale")
        self.cli("layer-plan", *args, success=False)

    def test_approved_reference_and_pika_performance(self):
        wav = self.root / "speech.wav"
        # Deterministic bursts of noise test timing only. No actor or inference is needed.
        run_ffmpeg(["-v", "error", "-f", "lavfi", "-i",
                    "anoisesrc=seed=10:duration=4:sample_rate=16000",
                    "-af", "volume='if(between(t,0.4,1.2)+between(t,1.9,2.6),0.2,0)':eval=frame",
                    "-c:a", "pcm_s16le", wav])
        ref = self.root / "ref.png"
        ref.write_bytes(self.png.getvalue())
        shot = self.shot(1) | {"cast": ["mira"], "narration": "别怕妈", "lip_sync": True,
                "production": {"workflow": "qwen-ref-1-research",
                "assets": {"characters": {"mira": {"view": "front"}}},
                "drama": {"group": "hall", "looks": {"mira": {"identity": "short hair", "wardrobe": "green coat"}},
                          "beats": [{"actor": "mira", "action": "lifts chin", "expression": "slight frown"}]},
                "dialogue": {"mode": "dialogue", "speaker": "mira", "mouth_visible": True,
                             "audio": {"path": wav.name, "sha256": fixture.bytes_sha(wav), "approved": True,
                                       "offset_seconds": 0, "duration_seconds": 3.5},
                             "windows": [{"start_seconds": 0.25, "end_seconds": 3.0}]}}}
        self.init("comic", {"title": "Pika", "h3_backend": "pika",
                            "production": {"director": {"qwen_research_only": True},
                                           "flow": {"scenes": [{"id": "s", "shot_ids": [1]}]}},
                            "visual_assets": {"characters": {"mira": {"references": [
                                {"path": "ref.png", "view": "front", "approved": True,
                                 "sha256": fixture.bytes_sha(ref)}]}}}, "shots": [shot]})
        plan = self.plan_and_approve()
        self.assertEqual(plan["drama_review"]["findings"], [])
        stills = self.fake("workflows/production_qwen_ref_api.json")
        with patch("ai_studio.core.production.routing.LocalVisualClient", return_value=stills):
            attempt = self.cli("render", 1, plan["plan_id"])
        self.assertIn("green coat", json.dumps(stills.jobs[0]))
        self.cli("advance", plan["plan_id"], "--selection", json.dumps({"1": attempt["attempt_id"]}))
        pid = self.plan_and_approve()["plan_id"]
        _, _, files = fixture.dialogue_take._build(self.root, 1)
        self.assertIn(b"slight frown", files["graph_api.json"])

        clip = self.old_video_fixture(self.cli("take-plan", 1)["render_frames"])
        target = self.root / "comfy-input"
        target.mkdir()
        remote = self.root / "comfy-output" / "dialogue_take"
        remote.mkdir(parents=True)
        graph = json.loads(fixture.dialogue_take._LANDSCAPE.read_bytes())
        service = fixture.FakeComfy(graph, self.png.getvalue(), clip.read_bytes())
        with (patch("ai_studio.core.comfy.client.input_dir", return_value=target),
              patch("ai_studio.core.comfy.client.output_dir", return_value=remote.parent),
              patch("ai_studio.core.comfy.client.endpoint", return_value="http://127.0.0.1:8188"),
              patch("ai_studio.core.comfy.client.object_info", return_value=fixture._caps(graph)),
              patch("ai_studio.core.production.routing.LocalVisualClient", return_value=service)):
            vid = self.cli("render", 1, pid)
        args = ["episode-qc", pid, "--selection", json.dumps({"1": vid["attempt_id"]})]
        first = self.cli(*args, success=False)
        self.assertIn("mouth_evidence_missing", first["flag_counts"], first)
        lips = first["scenes"][0]["shots"][0]["lip_sync"]
        marks = {"approved": True, "lip_scope_id": lips["lip_scope_id"], "events": [
            {"index": 0, "initial": "b", "audio_time": .5, "closed_frame": 12},
            {"index": 1, "initial": "p", "audio_time": .9, "closed_frame": 27},
            {"index": 2, "initial": "m", "audio_time": 2, "closed_frame": None}]}
        samples = [[i/20, int(8 <= i < 24 or 38 <= i < 52), 1] for i in range(70)]
        mouth = {"1": {"mandarin": marks, "observations": {"approved": True, "samples": samples,
                                    "video_sha256": vid["artifact"]["sha256"]}}}
        checked = self.cli(*args, "--mouth", json.dumps(mouth), success=False)
        self.assertEqual(checked["status"], "needs_review", checked)
        checked_lips = checked["scenes"][0]["shots"][0]["lip_sync"]
        self.assertEqual(checked_lips["method"], "approved_bound_mouth_observations")
        self.assertEqual(checked["flag_counts"]["check_closure_timing"], 1)
        self.assertEqual(checked["flag_counts"]["missing_closure"], 1)
        self.assertEqual(checked_lips["mandarin"]["events"][0]["character"], "别")
        marks["lip_scope_id"] = "0"*64
        self.assertEqual(self.cli(*args, "--mouth", json.dumps(mouth), success=False)["status"], "blocked")
