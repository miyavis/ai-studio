"""Synthetic silence/receipts only; no production music or model inference."""
from copy import deepcopy
import hashlib
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from threading import Thread
import unittest
from unittest.mock import patch
import wave

from ai_studio.core import music
from ai_studio.core.music import comfy_api, graphs
from ai_studio.core.music.config import ROUTES, intent


def _project(mode="song"):
    return {"title": "Synthetic fixture", "music": {
        "duration": 6, "lyrics": "[Verse]\n测试文字" if mode == "song" else "[Instrumental]",
        "tags": "soft textures, chamber arrangement", "bpm": 90,
        "keyscale": "D minor", "seed": 12,
    }}


def _wav(path, duration=1):
    with wave.open(str(path), "wb") as sound:
        sound.setparams((1, 2, 8000, 0, "NONE", "not compressed"))
        sound.writeframes(b"\0\0" * (8000 * duration))
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _capabilities(graph, *, dynamic=True):
    # Small fixture for actual Comfy port types/slots, not permissive JSON-only.
    outputs = {"CheckpointLoaderSimple": ["MODEL", "CLIP", "VAE"], "ModelSamplingAuraFlow": ["MODEL"],
               "TextEncodeAceStepAudio1.5": ["CONDITIONING"], "TextEncodeAceMusicFlash": ["CONDITIONING", "FLOAT"],
               "MiniMaxMusic3TextEncode": ["CONDITIONING", "FLOAT"], "CLIPTextEncode": ["CONDITIONING"],
               "ConditioningZeroOut": ["CONDITIONING"], "EmptyAceStep1.5LatentAudio": ["LATENT"],
               "EmptyAceMusicFlashLatentAudio": ["LATENT"], "EmptyMiniMaxMusic3LatentAudio": ["LATENT"],
               "EmptyLatentAudio": ["LATENT"], "KSampler": ["LATENT"], "VAEDecodeAudio": ["AUDIO"],
               "VAEDecodeAudioTiled": ["AUDIO"], "SaveAudioAdvanced": ["AUDIO"], "SaveAudio": ["AUDIO"],
               "UNETLoader": ["MODEL"], "LoraLoaderModelOnly": ["MODEL"], "DualCLIPLoader": ["CLIP"], "CLIPLoader": ["CLIP"], "VAELoader": ["VAE"]}
    caps = {}
    for node in graph.values():
        cls = node["class_type"]
        req = {}
        for name, value in node["inputs"].items():
            if isinstance(value, list):
                req[name] = [outputs[graph[value[0]]["class_type"]][value[1]]]
            elif dynamic and name in {"format", "plan_mode"}:
                req[name] = ["COMFY_DYNAMICCOMBO_V3", {"options": [
                    {"key": value, "inputs": {"required": {}, "optional": {}}}]}]
            elif name in {"format", "type", "device", "ckpt_name", "unet_name", "vae_name", "clip_name", "clip_name1",
                          "clip_name2", "lora_name", "weight_dtype", "sampler_name", "scheduler", "keyscale", "language", "timesignature"}:
                req[name] = [[value]]
            else:
                req[name] = [{str: "STRING", int: "INT", float: "FLOAT", bool: "BOOLEAN"}[type(value)]]
        caps[cls] = {"input": {"required": req}, "output": outputs[cls], "output_node": cls.startswith("SaveAudio")}
    return caps


class FakeComfy:
    identity = "http://127.0.0.1:8188"

    def __init__(self, graph, flac, *, legacy=False):
        self.graph, self.data = graph, flac
        if legacy:
            sink = graph["90"]["inputs"]
            graph["90"] = {"class_type": "SaveAudio", "inputs": {k: sink[k] for k in ("audio", "filename_prefix")}}
        self.caps = _capabilities(graph)
        self.posts, self.result, self.waits = [], {}, 0
        self.disconnected = self.hold = False

    def capabilities(self):
        return self.caps

    def check_output(self):
        pass

    def submit(self, graph):
        self.posts.append(graph)
        pid = f"test-{len(self.posts)}"
        self.result[pid] = {"prompt": [0, pid, graph], "status": {"status_str": "success", "completed": True},
                            "outputs": {"90": {"audio": [{"type": "output", "subfolder": "",
                                        "filename": graph["90"]["inputs"]["filename_prefix"] + "_00001_.flac"}]}}}
        if self.disconnected:
            raise TimeoutError("simulated lost acknowledgement")
        return pid

    def wait(self, prompt):
        self.waits += 1
        return None if self.hold else self.lookup(prompt)

    def lookup(self, prompt):
        return self.result.get(prompt)

    def recent(self):
        return self.result

    def read_output(self, filename):
        return self.data


class MusicRouteTests(unittest.TestCase):
    def test_catalog_graphs_connect_real_text_seed_model_and_output(self):
        self.assertEqual(8, len(music.routes()))
        for item in music.routes():
            route, mode = item["route_id"], item["modes"][0]
            with self.subTest(route=route):
                p = intent(_project(mode), route, mode)
                graph = graphs.compile_graph(p, 0, "studio_music_test")
                graphs.validate_live(graph, _capabilities(graph))
                weights = {value for node in graph.values() for value in node["inputs"].values()
                           if isinstance(value, str) and value.endswith(".safetensors")}
                self.assertEqual({x.split("/")[-1] for x in ROUTES[route].weights}, weights)
                self.assertEqual("flac", graph["90"]["inputs"]["format"])
                self.assertEqual(["9", 0], graph["90"]["inputs"]["audio"])
                self.assertEqual(0, graph["8"]["inputs"]["seed"])
                if ROUTES[route].duration_semantics == "upper_bound":
                    self.assertEqual(["5", 1], graph["7"]["inputs"]["seconds"])

    def test_history_rejects_unrelated_or_malformed_entries_before_hashing(self):
        prefix = "studio_music_expected"
        inputs = {"filename_prefix": prefix, "format": "flac"}
        graph = {graphs.OUTPUT: {"class_type": graphs.OUTPUT_CLASS, "inputs": inputs}}
        receipt = {"prompt_id": "job", "output_prefix": prefix, "graph_sha256": music.ledger.sha_object(graph)}
        status = {"completed": True}
        for name, history in (
            ("prompt", {"prompt": [0, "job"], "status": status}),
            ("job", {"prompt": [0, "other", graph], "status": status}),
            ("graph", {"prompt": [0, "job", []], "status": status}),
            ("sink", {"prompt": [0, "job", {graphs.OUTPUT: []}], "status": status}),
            ("class", {"prompt": [0, "job", {graphs.OUTPUT: {"class_type": "PreviewAudio", "inputs": inputs}}],
                       "status": status}),
            ("inputs", {"prompt": [0, "job", {graphs.OUTPUT: {"class_type": graphs.OUTPUT_CLASS, "inputs": []}}],
                        "status": status}),
            ("prefix", {"prompt": [0, "job", {graphs.OUTPUT: {"class_type": graphs.OUTPUT_CLASS,
                                                             "inputs": inputs | {"filename_prefix": "other"}}}],
                        "status": status}),
            ("format", {"prompt": [0, "job", {graphs.OUTPUT: {"class_type": graphs.OUTPUT_CLASS,
                                                             "inputs": inputs | {"format": "mp3"}}}],
                        "status": status}),
            ("status", {"prompt": [0, "job", graph], "status": []}),
        ):
            with self.subTest(name=name), patch.object(comfy_api, "graph_matches", return_value=True) as match:
                with self.assertRaises(music.MusicError):
                    comfy_api.history_status(history, receipt)
                match.assert_not_called()

    def test_refuses_uninstalled_weight_and_incompatible_dynamic(self):
        p = intent(_project(), "ace-music-flash", "song")
        g = graphs.compile_graph(p, 5, "unused")
        caps = _capabilities(g)
        caps["CheckpointLoaderSimple"]["input"]["required"]["ckpt_name"] = [[]]
        with self.assertRaisesRegex(music.MusicError, "缺少"):
            graphs.validate_live(g, caps)
        caps = _capabilities(g)
        caps["TextEncodeAceMusicFlash"]["input"]["required"]["plan_mode"][1]["options"][0]["key"] = "unsupported"
        with self.assertRaisesRegex(music.MusicError, "不支持"):
            graphs.validate_live(g, caps)

    def test_music_intent_rejects_ignored_lyrics_and_durations(self):
        with self.assertRaisesRegex(music.MusicError, "丢弃"):
            intent(_project(), "stable-audio-3-medium", "instrumental")
        with self.assertRaisesRegex(music.MusicError, "不支持"):
            intent(_project(), "stable-audio-3-small-music", "song")
        for bad in (True, -1, float("inf"), 301, "60"):
            with self.subTest(value=bad):
                project = _project()
                project["music"]["duration"] = bad
                with self.assertRaises(music.MusicError):
                    intent(project, "minimax-music-3", "song")


@unittest.skipUnless(shutil.which("ffprobe") and shutil.which("ffmpeg"), "FFmpeg tools required")
class MusicLedgerTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.project = self.root / "project.json"
        self.project.write_text(json.dumps(_project()), encoding="utf-8")
        self.wav = self.root / "source.wav"
        self.sha = _wav(self.wav)

    def _import(self, second=1, mode="song"):
        sha = _wav(self.wav, second)
        return music.import_audio(self.root, self.wav.name, sha, authorized=True, mode=mode)

    def test_import_lock_replace_aba_and_immutability(self):
        a, b = self._import(1), self._import(2)
        self.assertEqual(a["sha256"], self.sha)
        self.assertEqual(1, a["duration"])
        first = music.approve(self.root, a["candidate_id"], a["sha256"])
        with self.assertRaisesRegex(music.MusicError, "replace"):
            music.approve(self.root, b["candidate_id"], b["sha256"])
        second = music.approve(self.root, b["candidate_id"], b["sha256"], replace=True,
                               expected_approval_id=first["approval_id"])
        with self.assertRaisesRegex(music.MusicError, "已变化"):
            music.approve(self.root, a["candidate_id"], a["sha256"], replace=True,
                          expected_approval_id=first["approval_id"])
        third = music.approve(self.root, a["candidate_id"], a["sha256"], replace=True,
                              expected_approval_id=second["approval_id"])
        self.assertEqual(3, len({first["approval_id"],second["approval_id"],third["approval_id"]}))
        self.assertEqual(first["sha256"], third["sha256"])
        self.assertEqual(third, music.selected_track(self.root))
        (self.root / a["relpath"]).write_bytes(b"changed")
        with self.assertRaises(music.MusicError):
            music.selected_track(self.root)
        state = music.status(self.root)
        self.assertIsNone(state["selected"])
        self.assertEqual(third["approval_id"], state["active_approval_id"])

    def test_import_rejects_claim_missing_sha_paths_and_sfx_selection(self):
        with self.assertRaises(music.MusicError):
            music.import_audio(self.root, "source.wav", self.sha)
        with self.assertRaises(music.MusicError):
            music.import_audio(self.root, "source.wav", "0" * 64, authorized=True)
        for name in ("../source.wav", "C:/source.wav", "https://example.invalid/source.wav"):
            with self.assertRaises(music.MusicError):
                music.import_audio(self.root, name, self.sha, authorized=True)
        bad = self.root / "playlist.wav"
        bad.write_text("#EXTM3U\nhttps://example.invalid/music.wav\n")
        with self.assertRaisesRegex(music.MusicError, "签名"):
            music.import_audio(self.root, bad.name, hashlib.sha256(bad.read_bytes()).hexdigest(), authorized=True)
        self.assertEqual([], music.status(self.root)["candidates"])
        sfx = self._import(mode="sfx")
        with self.assertRaisesRegex(music.MusicError, "音效"):
            music.approve(self.root, sfx["candidate_id"], sfx["sha256"])

    def test_hardlink_input_rejected(self):
        linked = self.root / "link.wav"
        try:
            os.link(self.wav, linked)
        except OSError:
            self.skipTest("hardlinks unavailable")
        with self.assertRaisesRegex(music.MusicError, "硬链接"):
            music.import_audio(self.root, linked.name, self.sha, authorized=True)

    def test_local_cli_import_approve_and_status(self):
        def run(*args):
            result = subprocess.run([sys.executable, "-m", "ai_studio.cli.music", str(self.root), *args],
                                    capture_output=True, text=True, timeout=12)
            self.assertEqual(0, result.returncode, result.stderr)
            return json.loads(result.stdout)
        result = run("import", self.wav.name, self.sha, "--authorized")
        approved = run("approve", result["candidate_id"], result["sha256"])
        state = run("status")
        self.assertEqual(approved, state["selected"])

    @unittest.skipUnless(shutil.which("ffmpeg"), "ffmpeg required")
    def _fake(self, *, legacy=False):
        flac = self.root / "fixture.flac"
        subprocess.run(["ffmpeg", "-v", "error", "-i", str(self.wav), str(flac), "-y"], timeout=8, check=True)
        p = intent(_project(), "ace-step-turbo", "song")
        return FakeComfy(graphs.compile_graph(p, 0, "unused"), flac.read_bytes(), legacy=legacy)

    def test_preflight_legacy_checked_and_idempotent_generation(self):
        fake = self._fake(legacy=True)
        check = music.preflight(self.root, "ace-step-turbo", seed=0, api=fake)
        self.assertEqual("SaveAudio", check["output_node"])
        self.assertFalse(check["gpu_tested"])
        self.assertFalse(fake.posts)
        kwargs = {"seed": 0, "confirm_original": True, "accept_license": True, "api": fake}
        receipts = []
        a = music.render(self.root, "ace-step-turbo", on_submit=receipts.append, **kwargs)
        b = music.render(self.root, "ace-step-turbo", **kwargs)
        self.assertEqual(a, b)
        self.assertEqual("ready", a["state"])
        self.assertEqual(0, a["seed"])
        self.assertEqual([a["prompt_id"]], [r["prompt_id"] for r in receipts])
        self.assertEqual(1, len(fake.posts))
        locked = music.approve(self.root, a["candidate_id"], a["sha256"])
        updated = _project()
        updated["music"]["lyrics"] += "\n制作注释"
        self.project.write_text(json.dumps(updated), encoding="utf-8")
        with self.assertRaisesRegex(music.MusicError, "旧定稿失效"):
            music.selected_track(self.root)
        state = music.status(self.root)
        self.assertEqual(locked["approval_id"], state["active_approval_id"])
        self.assertTrue(state["candidates"][0]["stale"])

    def test_lost_ack_recovery_matches_original_graph_without_repost(self):
        fake = self._fake()
        fake.disconnected = True
        kwargs = {"seed": 3, "confirm_original": True, "accept_license": True, "api": fake}
        with self.assertRaisesRegex(music.MusicError, "lost acknowledgement"):
            music.render(self.root, "ace-step-turbo", **kwargs)
        waiting, = music.status(self.root)["candidates"]
        self.assertEqual("unconfirmed", waiting["state"])
        with self.assertRaisesRegex(music.MusicError, "不可重复提交"):
            music.render(self.root, "ace-step-turbo", **kwargs)
        for index in range(63):
            unrelated = deepcopy(fake.result["test-1"])
            job = f"unrelated-{index}"
            unrelated["prompt"][1] = job
            unrelated["prompt"][2][graphs.OUTPUT]["inputs"]["filename_prefix"] = f"other-{index}"
            fake.result[job] = unrelated
        with patch.object(comfy_api, "graph_matches", wraps=comfy_api.graph_matches) as match:
            recovered = music.recover(self.root, waiting["candidate_id"], api=fake)
        self.assertEqual("ready", recovered["state"])
        self.assertEqual("test-1", recovered["prompt_id"])
        self.assertEqual(1, len(fake.posts))
        # Verify the matching history during discovery and again before importing it.
        self.assertEqual(2, match.call_count)
        self.assertTrue(all(call.args[0] is fake.result["test-1"]["prompt"][2] for call in match.call_args_list))

    def test_lost_ack_recovery_refuses_two_matching_jobs(self):
        fake = self._fake(legacy=True)
        fake.disconnected = True
        with self.assertRaisesRegex(music.MusicError, "lost acknowledgement"):
            music.render(self.root, "ace-step-turbo", confirm_original=True, accept_license=True, api=fake)
        waiting, = music.status(self.root)["candidates"]
        duplicate = deepcopy(fake.result["test-1"])
        duplicate["prompt"][1] = "duplicate"
        fake.result["duplicate"] = duplicate
        with patch.object(comfy_api, "graph_matches", wraps=comfy_api.graph_matches) as match:
            with self.assertRaisesRegex(music.MusicError, "无法唯一确认"):
                music.recover(self.root, waiting["candidate_id"], api=fake)
        self.assertEqual(2, match.call_count)
        self.assertEqual("unconfirmed", music.status(self.root)["candidates"][0]["state"])
        self.assertEqual(1, len(fake.posts))

    def test_wrong_graph_and_wrong_output_cannot_publish(self):
        fake = self._fake()
        fake.hold = True
        waiting = music.render(self.root, "ace-step-turbo", confirm_original=True, accept_license=True, api=fake)
        self.assertEqual("submitted", waiting["state"])
        original = deepcopy(fake.result[waiting["prompt_id"]])
        fake.result[waiting["prompt_id"]]["prompt"][2]["8"]["inputs"]["seed"] = 99
        with self.assertRaisesRegex(music.MusicError, "历史记录无法证明"):
            music.recover(self.root, waiting["candidate_id"], api=fake)
        fake.result[waiting["prompt_id"]] = original
        original["outputs"]["90"]["audio"][0]["filename"] = "unrelated.flac"
        with self.assertRaisesRegex(music.MusicError, "不匹配"):
            music.recover(self.root, waiting["candidate_id"], api=fake)
        self.assertEqual("submitted", music.status(self.root)["candidates"][0]["state"])
        self.assertEqual(1, len(fake.posts))

    def test_guard_rechecks_before_dispatch(self):
        fake = self._fake()
        original = fake.capabilities
        def mutate():
            data = _project()
            data["music"]["tags"] = "new concept"
            self.project.write_text(json.dumps(data), encoding="utf-8")
            return original()
        fake.capabilities = mutate
        with self.assertRaisesRegex(music.MusicError, "配置已变更"):
            music.render(self.root, "ace-step-turbo", confirm_original=True, accept_license=True, api=fake)
        self.assertFalse(fake.posts)

    def test_selection_read_during_project_change_is_not_current(self):
        row = self._import()
        music.approve(self.root, row["candidate_id"], row["sha256"])
        original = music.ledger.verify_audio
        def mutate(*args):
            result = original(*args)
            self.project.write_text("{}", encoding="utf-8")
            return result
        with patch.object(music.ledger, "verify_audio", side_effect=mutate):
            with self.assertRaisesRegex(music.MusicError, "读取时发生变化"):
                music.selected_track(self.root)

    def test_real_loopback_cli_lost_ack_and_recovery(self):
        fake = self._fake()
        backend_output = self.root / "backend"
        backend_output.mkdir()
        paths = []

        class NativeHandler(BaseHTTPRequestHandler):
            def log_message(self, *_):
                pass
            def reply(self, body, status=200):
                raw = json.dumps(body).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)
            def do_GET(self):
                paths.append(("GET", self.path))
                if self.path == "/object_info":
                    self.reply(fake.capabilities())
                elif self.path == "/system_stats":
                    self.reply({"system": {"comfyui_version": "synthetic"} })
                elif self.path == "/history?max_items=64":
                    self.reply(fake.recent())
                elif self.path == "/history/test-1":
                    self.reply({"test-1": fake.lookup("test-1")})
                else:
                    self.send_error(404)
            def do_POST(self):
                paths.append(("POST", self.path))
                if self.path != "/prompt":
                    self.send_error(404)
                    return
                graph = json.loads(self.rfile.read(int(self.headers["Content-Length"])))["prompt"]
                seed = graph["8"]["inputs"]["seed"]
                if seed == 1:
                    self.reply({"error": {"type": "prompt_outputs_failed_validation", "message": "validation"},
                                "node_errors": {}}, 400)
                    return
                if seed == 2:
                    self.reply({"error": "unexpected 400"}, 400)
                    return
                pid = fake.submit(graph)
                out = fake.result[pid]["outputs"]["90"]["audio"][0]
                (backend_output / out["filename"]).write_bytes(fake.data)
                # Job accepted but no HTTP response. Break connection before
                # the caller learns the prompt_id, without a retry signal.
                self.close_connection = True

        try:
            server = HTTPServer(("127.0.0.1", 0), NativeHandler)
        except OSError:
            self.skipTest("loopback HTTP not available")
        th = Thread(target=server.serve_forever, daemon=True)
        th.start()
        try:
            env = {**os.environ, "COMFY_URL": f"http://127.0.0.1:{server.server_port}",
                   "COMFY_OUTPUT": str(backend_output)}

            def run(*args):
                return subprocess.run([sys.executable, "-m", "ai_studio.cli.music", str(self.root), *args],
                                      env=env, capture_output=True, text=True, timeout=15)

            checked = run("preflight", "ace-step-turbo", "--seed", "0")
            self.assertEqual(0, checked.returncode, checked.stderr)
            self.assertEqual("preflight_passed", json.loads(checked.stdout)["availability"])
            self.assertFalse(fake.posts)
            rejected = run("render", "ace-step-turbo", "--seed", "1", "--confirm-original", "--accept-license")
            self.assertEqual(1, rejected.returncode, rejected.stderr)
            result = json.loads(rejected.stdout)
            self.assertEqual("failed", result["state"])
            self.assertEqual("prompt_outputs_failed_validation", result["rejection"]["error_type"])
            ambiguous = run("render", "ace-step-turbo", "--seed", "2", "--confirm-original", "--accept-license")
            self.assertEqual(1, ambiguous.returncode)
            failed, = [r for r in music.status(self.root)["candidates"] if r["state"] == "unconfirmed"]
            self.assertEqual(2, failed["seed"])
            blocked = run("render", "ace-step-turbo", "--seed", "0", "--confirm-original", "--accept-license")
            self.assertEqual(1, blocked.returncode)
            retired = run("abandon", failed["candidate_id"], failed["pending_sha256"],
                          "--checked-queue-history", "--reason", "Verified original queue and history")
            self.assertEqual(0, retired.returncode, retired.stderr)
            self.assertEqual("abandoned", json.loads(retired.stdout)["state"])
            rendered = run("render", "ace-step-turbo", "--seed", "0", "--confirm-original", "--accept-license")
            self.assertEqual(1, rendered.returncode, rendered.stderr)
            record, = [r for r in music.status(self.root)["candidates"] if r["seed"] == 0]
            self.assertEqual("unconfirmed", record["state"])
            recovered = run("recover", record["candidate_id"])
            self.assertEqual(0, recovered.returncode, recovered.stderr)
            self.assertEqual("ready", json.loads(recovered.stdout)["state"])
            self.assertIn(("GET", "/history?max_items=64"), paths)
            self.assertEqual([("POST", "/prompt")] * 3, [x for x in paths if x[0] == "POST"])
            self.assertEqual(1, len(fake.posts))
        finally:
            server.shutdown()
            server.server_close()
            th.join(timeout=3)

    def test_abandon_exact_pending_proof_and_stale_recovery(self):
        fake = self._fake()
        fake.hold = True
        waiting = music.render(self.root, "ace-step-turbo", confirm_original=True, accept_license=True, api=fake)
        with self.assertRaisesRegex(music.MusicError, "必须确认"):
            music.abandon(self.root, waiting["candidate_id"], waiting["pending_sha256"], reason="review")
        with self.assertRaisesRegex(music.MusicError, "已变化"):
            music.abandon(self.root, waiting["candidate_id"], "f" * 64, reason="review", checked_queue_history=True)
        with self.assertRaisesRegex(music.MusicError, "人工终止原因"):
            music.abandon(self.root, waiting["candidate_id"], waiting["pending_sha256"],
                          reason="", checked_queue_history=True)
        retired = music.abandon(self.root, waiting["candidate_id"], waiting["pending_sha256"],
                                reason="reviewed original queue and history", checked_queue_history=True)
        self.assertEqual("abandoned", retired["state"])
        self.assertEqual("submitted", retired["previous_state"])
        self.assertEqual("test-1", retired["prompt_id"])
        self.assertEqual("abandoned", music.recover(self.root, waiting["candidate_id"], api=None)["state"])
        self.assertEqual(1, len(fake.posts))
        # Distinct later explicit render is allowed, still bounded by attempts.
        fake.hold = True
        waiting = music.render(self.root, "ace-step-turbo", seed=99, confirm_original=True, accept_license=True, api=fake)
        p = _project()
        p["music"]["tags"] = "different brief"
        self.project.write_text(json.dumps(p))
        recovered = music.recover(self.root, waiting["candidate_id"], api=fake)
        self.assertEqual("ready", recovered["state"])
        self.assertTrue(recovered["stale"])
        with self.assertRaisesRegex(music.MusicError, "不能批准旧候选"):
            music.approve(self.root, recovered["candidate_id"], recovered["sha256"])
        self.assertEqual(2, len(fake.posts))

    def test_terminal_error_only_releases_original_verified_request(self):
        fake = self._fake()
        fake.hold = True
        waiting = music.render(self.root, "ace-step-turbo", confirm_original=True, accept_license=True, api=fake)
        fake.result["test-1"]["status"] = {"status_str": "error", "completed": False}
        failure = music.recover(self.root, waiting["candidate_id"], api=fake)
        self.assertEqual("failed", failure["state"])
        self.assertEqual(1, len(fake.posts))


if __name__ == "__main__":
    unittest.main()
