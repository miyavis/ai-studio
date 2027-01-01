"""No inference: synthetic silent audio and a fake ComfyUI history."""
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest import mock
import wave

from ai_studio.core.asset_tasks.ledger import storage
from ai_studio.core.media.utils import ffmpeg_bin, ffprobe_bin
from ai_studio.core.project import director_voice as voice, director_voice_graph as graphs
from ai_studio.core.project.director_init import initialize
from ai_studio.core.director.dialogue import plan_dialogue


def silence():
    data = io.BytesIO()
    with wave.open(data, "wb") as out:
        out.setparams((1, 2, 24000, 0, "NONE", "not compressed"))
        out.writeframes(b"\0\0" * 12000)
    return data.getvalue()


def caps(mode="design"):
    def node(fields, output, sink=False):
        return {"input": {"required": {k: [v] for k,v in fields.items()}},
                "output": output, "output_node": sink}
    loader_class = "VoiceDesign" if mode == "design" else "CustomVoice"
    model = {"text": "STRING", "instruct": "STRING", "seed": "INT",
             "language": ["Chinese"], "model": "QWEN3_MODEL"}
    if mode == "custom":
        model.update(speaker=["Serena"], max_new_tokens="INT")
    return {
        "CR Text": node({"text": "STRING"}, ["STRING"]),
        "SaveAudioAdvanced": node({"filename_prefix": "STRING", "format": ["flac"],
                                   "audio": "AUDIO"}, [], True),
        "Qwen3Loader": node({"repo_id": [f"Qwen/Qwen3-TTS-12Hz-1.7B-{loader_class}"],
                             "source": ["HuggingFace"], "precision": ["bf16"], "attention": ["sdpa"],
                             "local_model_path": "STRING"}, ["QWEN3_MODEL"]),
        "Qwen3" + loader_class: node(model, ["AUDIO"]),
    }


class VoiceTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.project = self.root / "project.json"
        data = {"title": "Invented test scene",
                "voice_design": {"旁白": "温柔而清晰的原创虚构嗓音"},
                "voice_presets": {"旁白": "Serena"},
                "production": {"flow": {"scenes": [{"id": "a", "shot_ids": [1]}]}},
                "shots": [{"shot_id": 1, "duration": 4, "narration": "这是一句测试台词。",
                           "speaker": "旁白", "emotion": "平静",
                           "keyframe_t2i_prompt": "A quiet fictional room.",
                           "h3_motion_prompt": "Curtains drift gently.",
                           "production": {"dialogue": {"mode": "voiceover", "speaker": "旁白",
                                                       "mouth_visible": False}}}]}
        self.project.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        preview = initialize(self.root, "comic")
        self.revision = initialize(self.root, "comic", project_revision=preview["project_revision"])["project_revision"]
        # Layout-only model fixture: no real weights, not actual inference.
        self.model = self.root / "fake-model"
        for name in graphs._MODEL_FILES:
            path = self.model / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b"fixture")
        self.config("voice_design")
        self.api = mock.Mock()
        self.api.identity = "http://127.0.0.1:8188"
        self.api.capabilities.return_value = caps()
        self.audio = silence()

    def test_director_short_reaction_shares_voice_and_mix_edit_window(self):
        from ai_studio.core.soundtrack.timeline import _shot_windows
        data = json.loads(self.project.read_bytes())
        data["shots"][0]["duration"] = 1.5
        self.project.write_text(json.dumps(data), encoding="utf-8")
        self.assertEqual(voice._context(self.root, 1)[3]["duration"], 1.5)
        self.assertEqual(_shot_windows(data)[2], 72000)
        data["shots"][0]["duration"] = 1.49
        self.project.write_text(json.dumps(data), encoding="utf-8")
        with self.assertRaises(ValueError):
            voice._context(self.root, 1)
        with self.assertRaises(ValueError):
            _shot_windows(data)

    def config(self, mode):
        (self.model / "config.json").write_text(json.dumps({
            "model_type": "qwen3_tts", "tts_model_size": "1b7", "tts_model_type": mode}))

    def prepared(self, route="design"):
        before = self.project.read_bytes()
        plan = voice.plan(self.root, 1, self.model, route)
        self.assertEqual(before, self.project.read_bytes())
        self.assertFalse((self.root / "output/tts/director").exists())
        record = voice.prepare(self.root, 1, self.model, route, project_revision=self.revision,
                               plan_id=plan["plan_id"], confirm_authorized=True, api=self.api)
        self.api.submit.assert_not_called()
        graph = json.loads((self.root / record["graph_path"]).read_bytes())
        self.assertEqual("这是一句测试台词。", graph["10"]["inputs"]["text"])
        self.assertEqual(str(self.model), graph["13"]["inputs"]["local_model_path"])
        self.assertNotIn("12", graph)
        return record, graph

    def test_local_design_and_preset_preserve_author_voice(self):
        info, graph = self.prepared()
        self.assertIn("温柔而清晰的原创虚构嗓音", graph["11"]["inputs"]["text"])
        self.assertIn("平静", graph["11"]["inputs"]["text"])
        self.assertEqual("Qwen3VoiceDesign", graph["14"]["class_type"])
        self.assertEqual("prepared", info["status"])

    def test_custom_voice_preserves_preset_and_emotion(self):
        self.config("custom_voice")
        self.api.capabilities.return_value = caps("custom")
        _, graph = self.prepared("custom")
        self.assertEqual("Serena", graph["14"]["inputs"]["speaker"])
        self.assertEqual("平静", graph["11"]["inputs"]["text"])
        self.assertEqual("Qwen3CustomVoice", graph["14"]["class_type"])

    def test_missing_local_tokenizer_or_wrong_model_blocks(self):
        (self.model / "speech_tokenizer/model.safetensors").unlink()
        with self.assertRaises((ValueError, OSError)):
            voice.plan(self.root, 1, self.model, "design")
        self.api.submit.assert_not_called()
        self.assertFalse((self.root / "output/tts/director").exists())
        self.config("custom_voice")
        with self.assertRaises(ValueError):
            voice.plan(self.root, 1, self.model, "design")

    @unittest.skipUnless(ffprobe_bin() and ffmpeg_bin(), "需要本机 ffmpeg/ffprobe")
    def test_history_import_exact_graph_and_no_post_then_approve(self):
        record, graph = self.prepared()
        wav = self.root / "fixture.wav"
        flac = self.root / "fixture.flac"
        wav.write_bytes(self.audio)
        subprocess.run([ffmpeg_bin(), "-v", "error", "-n", "-i", str(wav), str(flac)], check=True)
        self.api.read_output.return_value = flac.read_bytes()
        job = "test-original-job"
        output = {"90":{"audio":[{"type":"output","subfolder":"",
                                 "filename":record["output_prefix"]+"_00001_.flac"}]}}
        self.api.lookup.return_value = {"prompt":[1, "different", graph],
                                        "status":{"completed": True,"status_str":"success"},
                                        "outputs":output}
        with self.assertRaises(ValueError):
            voice.import_history(self.root, record["plan_id"], job, api=self.api)
        self.api.read_output.assert_not_called()
        self.api.lookup.return_value["prompt"][1] = job
        candidate = voice.import_history(self.root, record["plan_id"], job, api=self.api)
        self.api.submit.assert_not_called()
        self.assertEqual("needs_review", candidate["status"])
        self.assertEqual("exact_local_history", candidate["provenance"]["kind"])
        # Explicit human timing, no time stretch or automatic approval.
        windows = [{"start_seconds": 0.0, "end_seconds": 0.5}]
        result = voice.approve(self.root, candidate["candidate_id"], candidate["audio"]["sha256"],
                               project_revision=self.revision, offset_seconds=0, duration_seconds=0.5,
                               windows=windows, confirmed_listen=True)
        project = json.loads(self.project.read_bytes())
        row = plan_dialogue(project, project["shots"][0], self.root)
        self.assertEqual("ready", row["status"])
        self.assertEqual(result["audio"]["sha256"], row["audio"]["sha256"])
        self.assertTrue(project["shots"][0]["production"]["dialogue"]["audio"]["approved"])

    @unittest.skipUnless(ffprobe_bin() and ffmpeg_bin(), "需要本机 ffmpeg/ffprobe")
    def test_multiple_unchanged_shots_can_bind_and_edit_invalidates_formal_audio(self):
        import copy
        project = json.loads(self.project.read_bytes())
        second = copy.deepcopy(project["shots"][0])
        second.update(shot_id=2, narration="这是第二句虚构台词。")
        project["shots"].append(second)
        project["production"]["flow"]["scenes"][0]["shot_ids"] = [1, 2]
        self.project.write_text(json.dumps(project, ensure_ascii=False), encoding="utf-8")
        revision = storage.sha(self.project.read_bytes())
        (self.root / "fixture.wav").write_bytes(self.audio)
        sha = storage.sha(self.audio)
        candidates = [voice.import_audio(self.root, sid, "fixture.wav", sha,
                              project_revision=revision, authorized=True) for sid in (1,2)]
        windows = [{"start_seconds": 0, "end_seconds": 0.5}]
        for candidate in candidates:
            result = voice.approve(self.root, candidate["candidate_id"], sha, project_revision=revision,
                                   offset_seconds=0, duration_seconds=0.5, windows=windows,
                                   confirmed_listen=True)
            revision = result["project_revision"]
        project = json.loads(self.project.read_bytes())
        for shot in project["shots"]:
            self.assertEqual("ready", plan_dialogue(project, shot, self.root)["status"])
        project["shots"][0]["narration"] = "第一镜的作者台词改变。"
        row = plan_dialogue(project, project["shots"][0], self.root)
        self.assertEqual("blocked", row["status"])
        self.assertIn("台词", row["findings"][-1]["message"])
        self.assertEqual("ready", plan_dialogue(project, project["shots"][1], self.root)["status"])
        project["shots"][1]["production"]["dialogue"]["windows"][0]["end_seconds"] = 0.4
        row = plan_dialogue(project, project["shots"][1], self.root)
        self.assertEqual("blocked", row["status"])
        self.assertIn("发声窗口", row["findings"][-1]["message"])

    @unittest.skipUnless(ffprobe_bin() and ffmpeg_bin(), "需要本机 ffmpeg/ffprobe")
    def test_same_prepared_graph_survives_unrelated_revision(self):
        record, graph = self.prepared()
        project = json.loads(self.project.read_bytes())
        project["title"] = "An unrelated title edit"
        self.project.write_text(json.dumps(project, ensure_ascii=False), encoding="utf-8")
        current = voice.plan(self.root, 1, self.model, "design")
        self.assertEqual(record["plan_id"], current["plan_id"])
        self.assertNotEqual(record["project_revision"], current["project_revision"])
        prepared = voice.prepare(self.root, 1, self.model, "design", project_revision=current["project_revision"],
                                 plan_id=current["plan_id"], confirm_authorized=True, api=self.api)
        self.assertEqual(record["project_revision"], prepared["project_revision"])
        self.assertEqual(graph, json.loads((self.root / prepared["graph_path"]).read_bytes()))
        self.api.submit.assert_not_called()

    @unittest.skipUnless(ffprobe_bin() and ffmpeg_bin(), "需要本机 ffmpeg/ffprobe")
    def test_authorized_existing_wav_cli_and_stale_revision_fail(self):
        (self.root / "fixture.wav").write_bytes(self.audio)
        def call(*args):
            result = subprocess.run([sys.executable, "-m", "ai_studio.cli.director_voice", str(self.root), *args],
                                    capture_output=True, encoding="utf-8", env=dict(os.environ, PYTHONIOENCODING="utf-8"),
                                    cwd=Path(__file__).resolve().parents[2], timeout=30)
            return result.returncode, json.loads(result.stdout)
        sha = storage.sha(self.audio)
        code, candidate = call("import-audio", "1", "fixture.wav", sha,
                             "--project-revision", self.revision, "--confirm-authorized")
        self.assertEqual(0, code, candidate)
        proposed = json.loads(self.project.read_bytes())
        proposed["shots"][0]["narration"] = "变化后的台词。"
        self.project.write_text(json.dumps(proposed), encoding="utf-8")
        code, rejected = call("approve", candidate["candidate_id"], sha, "--project-revision",
                              storage.sha(self.project.read_bytes()), "--offset", "0", "--duration", "0.5",
                              "--windows", '[{"start_seconds":0,"end_seconds":0.5}]', "--confirm-listened")
        self.assertEqual(2, code, rejected)
        self.assertIn("当前作者台词", rejected["reason"])
        self.assertNotIn("audio", json.loads(self.project.read_bytes())["shots"][0]["production"]["dialogue"])


if __name__ == "__main__":
    unittest.main()
