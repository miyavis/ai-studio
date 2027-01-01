"""0.11 actual CLI and FFmpeg; only ComfyUI inference/history are synthetic."""
import contextlib
import hashlib
import io
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
import wave

from PIL import Image

from ai_studio.cli import production
from ai_studio.core.comfy.runner import video_dialogue as dialogue_take
from ai_studio.core.media.utils import ffmpeg_bin, ffprobe_bin, run_ffmpeg
from ai_studio.core.music import approve, import_audio
from ai_studio.core.music_timeline import approve_timeline, plan_timeline


def bytes_sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def dump(value):
    return json.dumps(value, ensure_ascii=False)


def _caps(graph):
    """Fake object_info with literal sockets matching the actual requested graph."""
    caps = {}
    for node in graph.values():
        cls = node["class_type"]
        config = caps.setdefault(cls, {"input": {"required": {}, "optional": {}}, "output": ["*"] * 5,
                                        "output_node": cls in {"SaveImage", "SaveVideo"}})
        if cls == "LoadImage":
            config["output"] = ["IMAGE", "MASK"]
        for name, value in node["inputs"].items():
            if cls == "LoadImage" and name == "image":
                schema = [["placeholder.png"]]
            elif name == "images" and isinstance(value, dict) or name.startswith("images."):
                name = "images"
                schema = ["COMFY_AUTOGROW_V3", {"template": {"names": [f"image_{i}" for i in range(1, 9)],
                           "min": 1, "input": {"required": {"image": ["IMAGE"]}}}}]
            elif isinstance(value, list):
                schema = ["*"]
            elif name.endswith("_name") and name != "cache_name":
                previous = config["input"]["optional"].get(name, [[]])
                schema = [list(dict.fromkeys([*previous[0], value]))]
            else:
                schema = [{bool: "BOOLEAN", int: "INT", float: "FLOAT", str: "STRING"}[type(value)]]
            config["input"]["optional"][name] = schema
    # The V2 SaveVideo test server uses top-level codec, not the legacy alias.
    if "SaveVideo" in caps:
        caps["SaveVideo"]["input"]["optional"].pop("format.codec", None)
    return caps


class FakeComfy:
    def __init__(self, template, png, movie=None):
        self.template = template
        self.png, self.movie = png, movie
        self.jobs = []
        self.uploaded = []

    def capabilities(self):
        return _caps(self.template)

    def upload_image(self, path):
        self.uploaded.append(Path(path).read_bytes())
        return "locked-frame.png"

    def submit(self, graph):
        self.jobs.append(graph)
        return f"job{len(self.jobs)}"

    def wait(self, job):
        graph = self.jobs[-1]
        node = next(key for key, val in graph.items() if val["class_type"] in ("SaveImage", "SaveVideo"))
        ext = ".mp4" if self.movie is not None else ".png"
        return {"prompt": [0, job, graph], "status": {"status_str": "success", "completed": True},
                "outputs": {node: {"images": [{"filename": graph[node]["inputs"]["filename_prefix"] + "_00001_" + ext,
                                               "subfolder": "", "type": "output"}]}}}

    def read_output(self, entry):
        return self.movie if self.movie is not None else self.png


class DirectorToolsTests(unittest.TestCase):
    def test_public_status_and_review_migration_are_read_only(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            path = root / "project.json"
            path.write_text(dump({"shots": []}))
            original = path.read_bytes()
            for kind in ("mv", "comic"):
                cmd = ["ai_studio.cli.production", str(root), "status", "--kind", kind]
                with self.subTest(cmd=cmd):
                    completed = subprocess.run([sys.executable, "-m", *cmd], capture_output=True, timeout=20)
                    self.assertEqual(completed.returncode, 2, completed.stderr)
                    self.assertEqual(json.loads(completed.stdout)["status"], "migration_required")
                    self.assertEqual(path.read_bytes(), original)
                    self.assertFalse((root / "output").exists())


@unittest.skipUnless(ffmpeg_bin() and ffprobe_bin(), "需要 FFmpeg+ffprobe")
class DirectorEndToEnd(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.path = self.root / "project.json"
        self.png = io.BytesIO()
        Image.new("RGB", (320, 256), "#8199cf").save(self.png, format="PNG")

    def cli(self, *arguments, success=True):
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            ret = production.main([str(self.root), *map(str, arguments)])
        response = json.loads(output.getvalue())
        self.assertEqual(ret == 0, success, response)
        return response

    def save(self, doc):
        self.path.write_text(dump(doc), encoding="utf-8")

    def audio(self, name, seconds, *, mode=None, replace=None):
        path = self.root / name
        with wave.open(str(path), "wb") as out:
            out.setparams((1, 2, 8000, 0, "NONE", "not compressed"))
            out.writeframes(bytes(round(seconds * 8000) * 2))
        if mode is None:
            return path
        candidate = import_audio(self.root, name, bytes_sha(path), authorized=True, mode=mode)
        args = {"replace": True, "expected_approval_id": replace} if replace else {}
        return approve(self.root, candidate["candidate_id"], candidate["sha256"], **args)

    def shot(self, sid):
        return {"shot_id": sid, "duration": 4,
                "keyframe_t2i_prompt": "A stylized angular stone courtyard in muted daylight",
                "h3_motion_prompt": "The camera holds steady as a leaf drifts across the courtyard."}

    def init(self, kind, project):
        project["delivery_size"] = [320, 256]
        project["production"].update(width=320, height=256, fps=24)
        if not project.get("h3_backend"):
            project["production"].setdefault("director", {}).setdefault("video_workflow", "h3-director-i2v")
        self.save(project)
        preview = self.cli("init", "--kind", kind)
        self.assertEqual(preview["status"], "preview")
        self.cli("init", "--kind", kind, "--project-revision", preview["project_revision"])

    def plan_and_approve(self):
        plan = self.cli("plan")
        self.assertEqual(plan["status"], "ready")
        aid = plan["plan_id"]
        self.cli("review", aid)
        self.cli("approve", aid)
        return plan

    def fake(self, workflow_path, movie=None):
        graph = json.loads((self.root / workflow_path).read_bytes())
        return FakeComfy(graph, self.png.getvalue(), movie)

    def old_video_fixture(self, count):
        path = self.root / "original_fixture.mp4"
        run_ffmpeg(["-v","error","-y","-f","lavfi","-i","testsrc2=size=320x256:rate=24",
                    "-frames:v",str(count),"-an","-c:v","libx264","-threads","1","-pix_fmt","yuv420p",path])
        return path

    def render_stills_then_advance(self):
        still_plan = self.plan_and_approve()
        still_p = still_plan["plan_id"]
        service = self.fake("workflows/production_zimage_t2i_api.json")
        with patch("ai_studio.core.production.routing.LocalVisualClient", return_value=service):
            selections = {}
            for row in still_plan["shots"]:
                sid = row["shot_id"]
                selections[str(sid)] = self.cli("render", sid, still_p)["attempt_id"]
        self.cli("advance", still_p, "--selection", "{}" , success=False)
        advanced = self.cli("advance", still_p, "--selection", dump(selections))
        self.assertEqual(advanced["phase"], "video")
        self.assertTrue((self.root / advanced["project_backup"]).is_file())
        return still_plan

    def render_videos(self):
        plan = self.plan_and_approve()
        video = self.old_video_fixture(plan["shots"][0]["route"]["render_frames"])
        mode = plan["shots"][0]["route"]["render_mode"]
        template = ("workflows/production_mv_fl2va_api.json" if mode == "h3-director-fl2va"
                    else "workflows/production_director_i2v_api.json")
        vid_service = self.fake(template, movie=video.read_bytes())
        targets = {}
        with patch("ai_studio.core.production.routing.LocalVisualClient", return_value=vid_service):
            for item in plan["shots"]:
                sid = item["shot_id"]
                targets[str(sid)] = self.cli("render", sid, plan["plan_id"])["attempt_id"]
        self.assertEqual(vid_service.uploaded[0], self.png.getvalue())
        if mode == "h3-director-fl2va":
            self.assertEqual(vid_service.jobs[0]["11"]["inputs"]["last_frame"], ["18", 0])
        else:
            self.assertEqual(vid_service.uploaded, [self.png.getvalue()] * len(targets))
        self.assertNotIn("audio", vid_service.jobs[0]["13"]["inputs"])
        self.assertEqual(vid_service.jobs[0]["11"]["inputs"]["first_frame"], ["10", 0])
        return plan, targets

    def test_workbench_keeps_verified_stills_when_video_plan_awaits_review(self):
        from ai_studio.web.reads.model import project_snapshot
        self.init("mv", {"title":"Fixture", "music":{"lyrics":"First Second", "duration":8},
                        "production":{"flow":{"sections":[{"id":"a","start_seconds":0,"end_seconds":8}]}},
                        "shots":[self.shot(1),self.shot(2)]})
        self.audio("music.wav", 8, mode="song")
        timeline = plan_timeline(self.root)
        approve_timeline(self.root, timeline["timeline_id"])
        still = self.render_stills_then_advance()
        snapshot = project_snapshot(self.root)
        selection = snapshot["flow"]["visual"]["director_stills"]
        self.assertEqual(selection, {"verified":True,"frames_id":snapshot["project"]["production"]["director"]["frames_id"],
                                     "still_plan_id":still["plan_id"],"selected_count":2,"shot_ids":[1,2]})
        self.assertEqual(snapshot["production"]["approval_status"], "review_required")
        self.assertTrue(all(row["director_source_bound"] for row in snapshot["production"]["shots"]))
        video = self.plan_and_approve()
        approved = project_snapshot(self.root)
        self.assertEqual(approved["production"]["plan_id"],video["plan_id"])
        self.assertEqual(approved["flow"]["visual"]["director_stills"],selection)
        # Raw registered workflow pins differ even when only whitespace changes.
        workflow = self.root / "workflows/production_director_i2v_api.json"
        graph = workflow.read_bytes()
        try:
            workflow.write_bytes(graph + b" ")
            with patch("subprocess.Popen", side_effect=AssertionError("unexpected subprocess")):
                changed = project_snapshot(self.root)
            self.assertEqual(changed["production"]["status"], "blocked")
            self.assertNotEqual(changed["production"]["plan_id"], video["plan_id"])
            self.assertNotEqual(changed["production"]["approval_status"], "approved")
        finally:
            workflow.write_bytes(graph)
        # Replacing the authoritative selected manifest invalidates the proof.
        file = self.root / "output/production/director/frames" / (selection["frames_id"]+".json")
        raw = json.loads(file.read_text(encoding="utf-8"))
        artifact = self.root / raw["selection"][0]["artifact"]["path"]
        original = artifact.read_bytes()
        try:
            artifact.write_bytes(original + b"tampered")
            invalid = project_snapshot(self.root)
            self.assertNotIn("director_stills",invalid["flow"].get("visual",{}))
        finally:
            artifact.write_bytes(original)
        raw["selection"].pop()
        file.write_text(json.dumps(raw),encoding="utf-8")
        invalid = project_snapshot(self.root)
        self.assertNotIn("director_stills",invalid["flow"].get("visual",{}))

    def test_pika_workbench_requires_live_canonical_template(self):
        from ai_studio.core.production.pipeline import plan_project
        from ai_studio.web.reads.model import project_snapshot

        self.init("mv", {"title":"Pika", "h3_backend":"pika_h3_ref2va",
                        "music":{"lyrics":"[Instrumental]", "duration":4},
                        "production":{"flow":{"sections":[{"id":"a","start_seconds":0,"end_seconds":4}]}},
                        "shots":[self.shot(1)]})
        self.audio("music.wav", 4, mode="instrumental")
        approve_timeline(self.root, plan_timeline(self.root)["timeline_id"])
        self.render_stills_then_advance()
        project = json.loads(self.path.read_bytes())
        project["production"]["director"]["pika_attention_backend"] = "lowvram-8"
        self.save(project)
        plan = self.plan_and_approve()
        pinned = plan["shots"][0]["route"]["workflow_sha256"]
        self.assertEqual(pinned, dialogue_take._LANDSCAPE_LOWVRAM_SHA)
        substitute = self.root / "test-pika-workflow.json"
        graph = dialogue_take._LANDSCAPE_LOWVRAM.read_bytes()
        substitute.write_bytes(graph + b" ")  # Pika pins canonical JSON, not whitespace.
        with patch.object(dialogue_take, "_LANDSCAPE_LOWVRAM", substitute), patch(
            "subprocess.Popen", side_effect=AssertionError("unexpected subprocess")
        ), patch("ai_studio.core.production.video_adoption.adopted_candidates",
                 side_effect=AssertionError("viewer should never run production adoption QC")):
            current = project_snapshot(self.root)["production"]
            self.assertEqual((current["plan_id"], current["approval_status"]), (plan["plan_id"], "approved"))
            self.assertEqual(plan_project(self.root), plan)
            malformed = json.loads(graph)
            malformed["16"]["inputs"]["head_chunks"] = 4
            for payload in (json.dumps(malformed).encode(), b"not json", None):
                with self.subTest(payload=type(payload).__name__, present=substitute.exists()):
                    if payload is None:
                        substitute.unlink()
                    else:
                        substitute.write_bytes(payload)
                    blocked = project_snapshot(self.root)["production"]
                    self.assertEqual(blocked["status"], "blocked")
                    self.assertNotEqual(blocked["plan_id"], plan["plan_id"])
                    self.assertNotEqual(blocked["approval_status"], "approved")
                    self.assertEqual(plan_project(self.root)["status"], "blocked")

    def test_mv_performance_uses_local_marker_in_pika_only_after_stills(self):
        ref = self.root / "ref.png"
        ref.write_bytes(self.png.getvalue())
        shot = self.shot(2) | {"cast": ["lin"], "production": {
            "workflow": "qwen-ref-1-research", "assets": {"characters": {"lin": {"view": "front"}}},
            "drama": {"group": "platform", "entry": {"ticket": "folded"},
                      "looks": {"lin": {"identity": "short hair", "wardrobe": "blue coat"}},
                      "beats": [{"actor": "lin", "action": "unfolds ticket", "marker": "release"}]}}}
        self.init("mv", {"title": "Fixture", "music": {"lyrics": "First", "duration": 8},
                         "h3_backend": "pika", "production": {"director": {"qwen_research_only": True},
                         "flow": {"sections": [{"id": "a", "start_seconds": 0, "end_seconds": 8}]},
                         "timeline": {"markers": [{"time": 5.25, "label": "release", "kind": "beat"}]}},
                         "visual_assets": {"characters": {"lin": {"references": [
                             {"path": ref.name, "view": "front", "approved": True, "sha256": bytes_sha(ref)}]}}},
                         "shots": [self.shot(1), shot]})
        self.audio("music.wav", 8, mode="song")
        approve_timeline(self.root, plan_timeline(self.root)["timeline_id"])
        plan = self.plan_and_approve()
        self.assertEqual(["untracked"], [f["code"] for f in plan["drama_review"]["findings"]])
        selections = {}
        for sid, template in enumerate(("zimage_t2i", "qwen_ref"), 1):
            service = self.fake(f"workflows/production_{template}_api.json")
            with patch("ai_studio.core.production.routing.LocalVisualClient", return_value=service):
                selections[str(sid)] = self.cli("render", sid, plan["plan_id"])["attempt_id"]
        self.assertIn("ticket: folded", dump(service.jobs[0]))
        self.assertNotIn("unfolds ticket", dump(service.jobs[0]))
        self.cli("advance", plan["plan_id"], "--selection", dump(selections))
        video = self.plan_and_approve()
        self.assertEqual(30, video["shots"][1]["route"]["timing"]["markers"][0]["offset_frame"])
        _, _, files = dialogue_take._build(self.root, 2)
        data = json.loads(json.loads(files["graph_api.json"])["12"]["inputs"]["timeline_data"])
        prompt = data["segments"][0]["prompt"]
        self.assertEqual(1, prompt.count("Early in the shot, lin: unfolds ticket"))
        self.assertNotIn("1.25", prompt)

    def test_mv_optional_visual_handoff_uses_exact_approved_take(self):
        first = self.shot(1) | {"production": {"drama": {"group": "room", "exit": {"lamp": "lit"}}}}
        second = self.shot(2) | {"production": {"drama": {"group": "room", "entry": {"lamp": "lit"}}}}
        self.init("mv", {"title": "Fixture", "music": {"lyrics": "First", "duration": 8},
                         "production": {"flow": {"sections": [{"id": "a", "start_seconds": 0, "end_seconds": 8}]}},
                         "shots": [first, second]})
        self.audio("music.wav", 8, mode="song")
        approve_timeline(self.root, plan_timeline(self.root)["timeline_id"])
        self.render_stills_then_advance()
        plan = self.plan_and_approve()
        clip = self.old_video_fixture(plan["shots"][0]["route"]["render_frames"])
        service = self.fake("workflows/production_director_i2v_api.json", movie=clip.read_bytes())
        with patch("ai_studio.core.production.routing.LocalVisualClient", return_value=service):
            take = self.cli("render", 1, plan["plan_id"])
        self.assertIn("End: lamp: lit", dump(service.jobs[0]))
        args = ["video-visual-review", 1, take["attempt_id"], "--sha256", take["artifact"]["sha256"],
                "--notes", "Fixture primary", "--independent-notes", "Fixture secondary", "--exit-state"]
        for value in (None, {}, {"lamp": "dark"}):
            self.assertEqual("blocked", self.cli(*args, dump(value), success=False)["status"])
        response = self.cli(*args, dump({"lamp": "lit"}))
        self.assertEqual(2, response["next_shot_id"])
        receipt = json.loads((self.root / response["path"]).read_bytes())
        self.assertEqual({"lamp": "lit"}, receipt["observed_exit"])
        self.assertNotIn("next_entry", receipt)

    def test_instrumental_short_delivery(self):
        self.check_short_delivery(2)

    def test_six_shot_short_delivery(self):
        self.check_short_delivery(6)

    def check_short_delivery(self, count):
        from ai_studio.web.reads.model import project_snapshot
        from ai_studio.core.postprocess.evidence import EXPORTS
        self.root = self.root / "short" / "coast"
        self.root.mkdir(parents=True)
        self.path = self.root / "project.json"
        self.init("mv", {"title": "Coast", "music": {"duration": 4 * count, "instrumental": True},
                         "production": {"flow": {"sections": [{"id": "a", "start_seconds": 0, "end_seconds": 4 * count}]}},
                         "shots": [self.shot(i+1) for i in range(count)]})
        self.audio("music.wav", 4 * count, mode="instrumental")
        timeline = plan_timeline(self.root)
        approve_timeline(self.root, timeline["timeline_id"])
        self.render_stills_then_advance()
        plan, targets = self.render_videos()
        self.approve_visuals(plan, targets)
        result = self.cli("compose", plan["plan_id"], "--selection", dump(targets),
                          "--destination", "output/master.mp4")
        ep = f"{EXPORTS}/{result['export_id']}/export.json"
        export = json.loads((self.root / ep).read_bytes())
        snap = project_snapshot(self.root)
        self.assertEqual(snap["category"], "short")
        self.assertEqual(snap["delivery"]["formal_status"], "composed")
        folder = self.root / "output/delivery"
        folder.mkdir(exist_ok=True)
        shutil.copyfile(self.root / result["destination"], folder / "final.mp4")
        rows = []
        for pick, cut in zip(export["selection"], snap["delivery"]["formal_exports"][0]["cuts"]):
            sid, aid, pid = pick["shot_id"], pick["attempt_id"], plan["plan_id"]
            rp = f"output/production/attempts/{pid}/{sid}/{aid}/result.json"
            qp = f"output/production/video_visual_qc/{pid}/{sid:02d}-{aid}.json"
            rows.append({**cut, "selection": pick, "source_result": {"path": rp, "sha256": bytes_sha(self.root / rp)},
                         "source_review": {"qc_path": qp, "qc_sha256": bytes_sha(self.root / qp), "conclusion": "GO",
                                           "source_attempt_id": aid, "source_sha256": pick["artifact"]["sha256"]}})
        manifest = folder / "creative-manifest.json"
        digest = result["sha256"]
        manifest.write_text(dump({"official_export": ep, "official_export_sha256": bytes_sha(self.root / ep),
            "official_mp4_sha256": digest, "timeline_id": timeline["timeline_id"], "shots": rows, "sidecars": {},
            "result": {"output_sha256": digest, "frames": 96 * count, "fps": 24, "size": [320, 256]}}), encoding="utf8")
        # Synthetic independent observations, confined to the temporary project.
        report = {"manifest_sha256": bytes_sha(manifest), "file_sha256": digest, "baseline_sha256": digest,
                  "video": {"nb_read_frames": str(96 * count), "width": 320, "height": 256}, "sidecars": {},
                  "audio_mode": "instrumental", "approved_audio_sha256": export["soundtrack"]["sha256"],
                  "derivatives": [], "shot_sample_compare": [{"shot": i+1} for i in range(count)],
                  "audio_exact_packet_equality": True, "sidecar_byte_equality": True,
                  "all_selected_source_artifact_result_qc_hashes_verified": True,
                  "all_source_order_and_frame_intervals_verified": True,
                  "status": "independent_final_qc_GO_evidence_only_not_release", "final_review": "GO"}
        (folder / "independent-final-acceptance.json").write_text(dump(report), encoding="utf8")
        accepted = project_snapshot(self.root)
        self.assertEqual(accepted["delivery"]["formal_status"], "accepted")
        if shutil.which("node"):
            web = self.root.parent / "web"
            shutil.copytree(Path(__file__).resolve().parents[2] / "src/ai_studio/web/static", web)
            (web / "package.json").write_text('{"type":"module"}', encoding="utf8")
            script = """
                import {deriveTimeline} from './studio-timeline.js';
                import {filmTimeline} from './studio-short-film.js';
                import {readFileSync} from 'node:fs';
                const s=JSON.parse(readFileSync(0,'utf8'));
                const model=deriveTimeline(s,[],s.kind);
                const film=filmTimeline(model,s,false);
                console.log(JSON.stringify(film.stages.map(x=>[x.id,x.state])));
            """
            check = subprocess.run(["node", "--input-type=module", "-e", script], cwd=web, input=dump(accepted).encode(),
                                   capture_output=True, check=True)
            self.assertEqual(json.loads(check.stdout), [[key, "complete"] for key in
                             ("concept", "music", "media", "shots", "stills", "video", "delivery", "post")])
        (folder / "short-preview.json").write_text("{}", encoding="utf8")
        delivery = project_snapshot(self.root)["delivery"]
        self.assertEqual((delivery["preview_status"], delivery["formal_status"]), ("blocked", "accepted"))
        (folder / "final.mp4").write_bytes(b"broken")
        self.assertEqual(project_snapshot(self.root)["delivery"]["formal_status"], "composed")

    def test_mv_shots_compose_exact_cuts_and_independent_lyrics(self):
        self.init("mv", {"title":"Fixture", "music":{"lyrics":"First\nSecond\nFirst","duration":8},
                         "production":{"flow":{"sections":[{"id":"a","start_seconds":0,"end_seconds":5},
                                                              {"id":"b","start_seconds":5,"end_seconds":8}]},
                                       "timeline":{"markers":[{"time":2.25,"label":"beat","kind":"beat"}],
                                                   "captions":[{"start_seconds":2,"end_seconds":5,"text":"跨镜歌词"}]}},
                         "shots":[self.shot(1),self.shot(2)],
                         "quality":{"enabled":True,"storyboard_review":True}})
        self.audio("music.wav", 8, mode="song")
        timeline = plan_timeline(self.root)
        approve_timeline(self.root, timeline["timeline_id"])
        self.render_stills_then_advance()
        plan, targets = self.render_videos()
        self.assertEqual(plan["shots"][1]["route"]["timing"]["start_frame"], 96)
        self.assertEqual(plan["production_flow"]["timeline_id"], timeline["timeline_id"])
        args = ("compose", plan["plan_id"], "--selection", dump(targets), "--destination", "output/成片.mp4")
        receipt = self.cli(*args)
        self.assertEqual(receipt["frames"], 192)
        from ai_studio.web.reads.model import project_snapshot
        current = project_snapshot(self.root)["timeline_evidence"]["delivery"]
        self.assertEqual(current["currentFormal"], 0)
        self.assertIsNone(current["currentFinal"])
        self.assertEqual(bytes_sha(self.root / receipt["destination"]), receipt["sha256"])
        self.assertIn("00:00:02,000 --> 00:00:05,000",
                      (self.root / receipt["sidecars"]["字幕.srt"]).read_text())
        self.cli(*args, success=False)
        self.audio("new.wav", 8.01, mode="song", replace=receipt["soundtrack"]["approval_id"])
        changed = project_snapshot(self.root)["timeline_evidence"]["delivery"]
        self.assertIsNone(changed["currentFormal"])
        self.assertEqual(changed["formal"], [0])
        self.cli("render", 1, plan["plan_id"], success=False)
        self.cli("compose", plan["plan_id"], "--selection", dump(targets),
                 "--destination", "output/not-published.mp4", success=False)
        self.assertFalse((self.root / "output/not-published.mp4").exists())

    def test_mv_short_cuts_render_full_h3_minimum_and_compose_exact_frames(self):
        self.init("mv", {"title":"Short cuts", "music":{"lyrics":"[Instrumental]","duration":4.5},
                         "production":{"flow":{"sections":[{"id":"a","start_seconds":0,"end_seconds":4.5}]}},
                         "shots":[self.shot(1) | {"duration":1.5}, self.shot(2) | {"duration":3}]})
        self.audio("music.wav", 4.5, mode="instrumental")
        timeline = plan_timeline(self.root)
        approve_timeline(self.root, timeline["timeline_id"])
        self.render_stills_then_advance()
        plan, picks = self.render_videos()
        routes = [row["route"] for row in plan["shots"]]
        self.assertEqual([36, 72], [route["timing"]["frames"] for route in routes])
        self.assertEqual([107, 107], [route["render_frames"] for route in routes])
        out = self.cli("compose", plan["plan_id"], "--selection", dump(picks), "--destination", "output/short-cuts.mp4")
        self.assertEqual(out["frames"], 108)
        report = self.cli("audience-review", "--export-id", out["export_id"])
        self.assertEqual(report["status"], "advisory")
        self.assertEqual([c["planned_render_frames"] for c in report["cuts"]], [107, 107])
        self.assertEqual([c["edit_frames"] for c in report["cuts"]], [36, 72])

    def test_comic_short_fl2va_keeps_both_endpoints(self):
        tail = self.root / "tail.png"
        Image.new("RGB", (320, 256), "#cf4f69").save(tail)
        shot = self.shot(1) | {"duration":1.5, "production":{"tail_frame":{
            "path":tail.name,"approved":True,"sha256":bytes_sha(tail)}}}
        self.init("comic", {"title":"Short endpoint", "h3_backend":"fl2va",
                            "production":{"flow":{"scenes":[{"id":"s","shot_ids":[1]}]}}, "shots":[shot]})
        self.render_stills_then_advance()
        plan, picks = self.render_videos()
        route = plan["shots"][0]["route"]
        self.assertEqual((route["timing"]["frames"], route["render_frames"]), (36, 107))
        self.approve_visuals(plan, picks)
        out = self.cli("compose", plan["plan_id"], "--selection", dump(picks), "--destination", "output/short-fl2va.mp4")
        self.assertEqual(out["frames"], 36)

    def test_formal_comic_requires_visual_go_but_draft_is_not_delivery(self):
        self.init("comic", {"title": "Visual gate", "music":{"duration":4,"lyrics":"[Instrumental]"}, "production": {"flow": {"scenes": [{"id": "s", "shot_ids": [1]}]}},
                            "shots": [self.shot(1)]})
        self.render_stills_then_advance()
        plan, picks = self.render_videos()
        args = ("compose", plan["plan_id"], "--selection", dump(picks))
        self.cli(*args, "--destination", "output/blocked.mp4", success=False)
        self.assertFalse((self.root / "output/blocked.mp4").exists())
        result = self.cli(*args, "--draft", "--destination", "output/drafts/preview.mp4")
        self.assertEqual(result["status"], "draft")
        self.assertNotIn("export_id", result)
        self.assertFalse(list((self.root / "output/production/director/exports").glob("*/export.json")))
        self.cli(*args, "--draft", "--destination", "output/not-a-draft.mp4", success=False)
        self.approve_visuals(plan, picks)
        self.cli(*args, "--destination", "output/final.mp4", success=False)  # approved soundtrack still required
        self.audio("bgm.wav",4,mode="instrumental")
        result = self.cli(*args, "--destination", "output/final.mp4")
        self.assertEqual(result["status"], "composed")
        self.assertEqual(len(result["visual_review_proofs"]), 1)

    def approve_visuals(self, plan, picks):
        from ai_studio.core.production import pipeline
        for sid, aid in picks.items():
            candidate = next(a for a in pipeline._receipts(self.root, plan["plan_id"], int(sid)) if a["attempt_id"] == aid)
            self.cli("video-visual-review", int(sid), aid, "--sha256", candidate["artifact"]["sha256"],
                     "--notes", "Synthetic primary observation", "--independent-notes", "Independent synthetic observation")

    def test_animation_voiceover_and_authorized_bgm_mix(self):
        wav = self.audio("voice.wav", 5)
        shot = self.shot(1) | {"narration":"原创旁白", "no_anchor":True,
                              "production":{"dialogue":{"mode":"voiceover","speaker":"narrator","mouth_visible":False,
                                  "audio":{"path":wav.name,"sha256":bytes_sha(wav),"offset_seconds":0.5,
                                           "duration_seconds":2,"approved":True},
                                  "windows":[{"start_seconds":0.25,"end_seconds":1.5}]}}}
        self.init("comic", {"title":"Comic","music":{"duration":4,"lyrics":"[Instrumental]"},
                            "production":{"flow":{"scenes":[{"id":"s","shot_ids":[1]}]}},"shots":[shot]})
        self.audio("bgm.wav", 4, mode="instrumental")
        self.render_stills_then_advance()
        plan, targets = self.render_videos()
        self.approve_visuals(plan, targets)
        out = self.cli("compose", plan["plan_id"], "--selection", dump(targets), "--destination", "output/comic.mp4")
        self.assertEqual(out["frames"], 96)
        self.assertIn("原创旁白", (self.root / out["sidecars"]["字幕.srt"]).read_text())
        self.assertEqual(out["soundtrack"]["mode"], "instrumental")

    def test_explicit_pi_fl2va_uses_approved_tail_and_preserves_complete_delivery(self):
        tail = self.root / "tail.png"
        Image.new("RGB", (320, 256), "#cf4f69").save(tail)
        shot = self.shot(1) | {"production": {"tail_frame": {"path": tail.name,
                            "approved": True, "sha256": bytes_sha(tail)}}}
        self.init("comic", {"title": "Endpoint", "h3_backend": "fl2va",
                            "production": {"flow": {"scenes": [{"id": "s", "shot_ids": [1]}]}},
                            "shots": [shot]})
        self.render_stills_then_advance()
        plan, targets = self.render_videos()
        self.assertEqual(plan["shots"][0]["route"]["workflow_id"], "h3-director-fl2va")
        self.assertEqual(plan["shots"][0]["route"]["director_tail"]["sha256"], bytes_sha(tail))
        self.approve_visuals(plan, targets)
        out = self.cli("compose", plan["plan_id"], "--selection", dump(targets), "--destination", "output/fl2va.mp4")
        self.assertEqual(out["frames"], 96)
        Image.new("RGB", (320, 256), "#bfc361").save(tail)
        self.cli("render", 1, plan["plan_id"], success=False)

    def test_native_pika_original_audio_single_dispatch_and_manual_import(self):
        # Explicit authorized silent WAV fixture. No music or speech model.
        wav = self.audio("scene.wav", 4)
        shot = self.shot(1) | {"cast": ["mira"], "narration": "示例台词", "lip_sync": True,
                              "production": {"workflow": "qwen-ref-1-research",
                              "assets": {"characters": {"mira": {"view": "front"}}},
                              "dialogue": {"mode": "dialogue", "speaker": "mira", "mouth_visible": True,
                                           "audio": {"path": wav.name, "sha256": bytes_sha(wav), "approved": True,
                                                     "offset_seconds": 0, "duration_seconds": 3.5},
                                           "windows": [{"start_seconds": 0.25, "end_seconds": 3.0}]}}}
        ref = self.root / "ref.png"
        ref.write_bytes(self.png.getvalue())
        self.init("comic", {"title": "Pika", "h3_backend": "pika",
                            "production": {"director": {"qwen_research_only": True},
                                           "flow": {"scenes": [{"id": "s", "shot_ids": [1]}]}},
                            "visual_assets": {"characters": {"mira": {"references": [
                                {"path": "ref.png", "view": "front", "approved": True, "sha256": bytes_sha(ref)}]}}},
                            "shots": [shot]})
        still = self.plan_and_approve()
        fake_stills = self.fake("workflows/production_qwen_ref_api.json")
        with patch("ai_studio.core.production.routing.LocalVisualClient", return_value=fake_stills):
            attempt = self.cli("render", 1, still["plan_id"])
        self.cli("advance", still["plan_id"], "--selection", dump({"1": attempt["attempt_id"]}))
        plan = self.plan_and_approve()
        self.assertEqual(plan["shots"][0]["route"]["render_mode"], "pika-dialogue-take")
        self.assertEqual(plan["shots"][0]["route"]["audio_guide"]["audio"]["sha256"], bytes_sha(wav))
        pack = self.cli("take-plan", 1)
        clip = self.old_video_fixture(pack["render_frames"])
        target = self.root / "comfy-input"
        target.mkdir()
        remote = self.root / "comfy-output" / "dialogue_take"
        remote.mkdir(parents=True)
        graph = json.loads(dialogue_take._LANDSCAPE.read_bytes())
        service = FakeComfy(graph, self.png.getvalue(), clip.read_bytes())
        with (patch("ai_studio.core.comfy.client.input_dir", return_value=target),
              patch("ai_studio.core.comfy.client.output_dir", return_value=remote.parent),
              patch("ai_studio.core.comfy.client.endpoint", return_value="http://127.0.0.1:8188"),
              patch("ai_studio.core.comfy.client.object_info", return_value=_caps(graph)),
              patch("ai_studio.core.production.routing.LocalVisualClient", return_value=service)):
            rendition = self.cli("render", 1, plan["plan_id"])
            self.assertEqual(rendition["status"], "rendered")
            self.assertEqual(self.cli("render", 1, plan["plan_id"])["attempt_id"], rendition["attempt_id"])
            self.assertEqual(len(service.jobs), 1)
            d = json.loads(service.jobs[0]["12"]["inputs"]["timeline_data"])
            self.assertEqual(len(d["segments"][0]["refAudios"]), 1)
            self.assertNotIn("audio", service.jobs[0]["6"]["inputs"])
            with patch.object(service, "wait", side_effect=RuntimeError("client timed out")):
                pending = self.cli("new-take", 1, plan["plan_id"], success=False)
            self.assertEqual(pending["status"], "submitted")
            self.assertEqual(len(service.jobs), 2)
            with (patch("ai_studio.core.production.durable.HistoryClient", return_value=service),
                  patch.object(service, "lookup", service.wait, create=True)):
                recovered = self.cli("recover", 1, pending["attempt_id"], plan["plan_id"])
            self.assertEqual(recovered["status"], "rendered")
            self.assertEqual(len(service.jobs), 2, "recover must never submit a third job")
            staged = self.cli("take-stage", 1, "--take-plan-id", pack["plan_id"])
            manual_graph = json.loads(Path(staged["graph"]).read_bytes())
            name = manual_graph["7"]["inputs"]["filename_prefix"].split("/")[-1] + "_00001_.mp4"
            source = remote / name
            shutil.copyfile(clip, source)
            history = {"observed": {"prompt": [0, "observed", manual_graph],
                       "status": {"completed": True, "status_str": "success"},
                       "outputs": {"7": {"images": [{"type": "output", "subfolder": "dialogue_take", "filename": name}]}}}}
            with patch("ai_studio.core.comfy.client._get_json", return_value=history):
                imported = self.cli("take-import", 1, plan["plan_id"], "--take-plan-id", pack["plan_id"],
                                    "--prompt-id", "observed", "--video-sha256", bytes_sha(source))
        self.assertEqual(imported["provenance"], "EXACT_LOCAL_HISTORY_AND_APPROVED_INPUTS")
        self.approve_visuals(plan, {"1": imported["attempt_id"]})
        delivered = self.cli("compose", plan["plan_id"], "--selection", dump({"1": imported["attempt_id"]}),
                             "--destination", "output/speaking.mp4")
        self.assertEqual(delivered["frames"], 96)
        self.assertIn("示例台词", (self.root / delivered["sidecars"]["字幕.srt"]).read_text())

    def test_explicit_pika_visual_only_is_not_swapped_to_pi(self):
        self.init("comic", {"title":"Pika visual only", "h3_backend":"pika_h3_ref2va",
                            "production":{"flow":{"scenes":[{"id":"s","shot_ids":[1]}]}},
                            "shots":[self.shot(1)]})
        self.render_stills_then_advance()
        plan = self.plan_and_approve()
        route = plan["shots"][0]["route"]
        self.assertEqual(route["workflow_id"], "pika-dialogue-take")
        self.assertIsNone(route["audio_guide"])
        take_plan = self.cli("take-plan", 1)
        self.assertEqual(take_plan["mode"], "none")
        self.assertIsNone(take_plan["mouth_audio_input"])

    def test_short_pika_packet_uses_approved_render_frames(self):
        self.init("comic", {"title":"Short Pika", "h3_backend":"pika_h3_ref2va",
                            "production":{"flow":{"scenes":[{"id":"s","shot_ids":[1]}]}},
                            "shots":[self.shot(1) | {"duration":1.5}]})
        self.render_stills_then_advance()
        plan = self.plan_and_approve()
        route = plan["shots"][0]["route"]
        packet = self.cli("take-plan", 1)
        self.assertEqual((packet["shot_frames"], packet["render_frames"]), (36, 107))
        self.assertEqual(packet["render_frames"], route["render_frames"])
        prepared = self.cli("take-prepare", 1, "--take-plan-id", packet["plan_id"])
        graph = json.loads((self.root / prepared["bundle"] / "graph_api.json").read_text(encoding="utf-8"))
        timeline = json.loads(graph["12"]["inputs"]["timeline_data"])
        self.assertEqual(graph["12"]["inputs"]["total_frames"], 107)
        self.assertEqual(timeline["totalFrames"], 107)
        self.assertEqual(timeline["segments"][0]["frameCount"], 107)
        self.assertIn("opening third", timeline["segments"][0]["prompt"])
