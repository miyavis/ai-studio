"""Inspect Pika director payloads using opaque file fixtures and mocked services."""
import io
import json
import tempfile
import unittest
from contextlib import ExitStack, redirect_stdout
from pathlib import Path
from unittest.mock import patch

from tests.fixtures import legacy_mv as run_mv

from ai_studio.core.comfy import client as comfy
from ai_studio.core.comfy.runner import video_graph
from ai_studio.core.comfy.runner import common
from ai_studio.core.cache import voice as voice_cache
from ai_studio.core.prompts import h3, lint as prompt_lint
from ai_studio.core.comfy import runner as wr
from ai_studio.core.project import schema as validation

WF = Path(__file__).resolve().parents[2] / "workflows" / "video"


class PikaAudioIntentTests(unittest.TestCase):
    def prompt(self, kind="comic", *, line="测试", speaker="A", lip_sync=True,
               cast=None, song_vocals=True, seconds=124/24):
        with tempfile.TemporaryDirectory() as tmp, ExitStack() as m:
            root = Path(tmp)
            frames, output = root / "frames", root / "output"
            frames.mkdir()
            output.mkdir()
            song, excerpt, voice = [root / n for n in ("song.wav", "slice.wav", "voice.flac")]
            for f in (frames / "001.png", song, excerpt, voice):
                f.write_bytes(b"opaque test fixture")
            shot = {"shot_id": 1, "duration": seconds, "h3_motion_prompt": "The camera holds still.",
                    "keyframe_t2i_prompt": "A seated listener.", "narration": line,
                    "speaker": speaker, "lip_sync": lip_sync}
            if cast is not None:
                shot["cast"] = cast
            project = {"shots": [shot], "onscreen_speaker": "A", "character_anchor": "A in a coat",
                       "music": {"lyrics": line if song_vocals and kind == "mv" else "[Instrumental]"}}
            recorded = []
            def submit(tasks):
                recorded.extend(tasks)
                return {1: {"prompt_id": "test", "error": None}}
            for owner, name, opts in ((voice_cache, "matching_voice", {"return_value": voice}),
                               (video_graph, "_slice_pika_audio_reference", {"return_value": excerpt}),
                               (video_graph, "pika_task_type", {"return_value": "mock"}),
                               (comfy, "free_vram", {}), (comfy, "upload_image", {"return_value": "ref.png"}),
                               (comfy, "upload_audio", {"return_value": "ref.wav"}),
                               (comfy, "queue_prompts", {"side_effect": submit}),
                               (comfy, "wait_for_all", {"return_value": {1: {"status": "success", "history": {}}}}),
                               (common, "_copy_videos", {"return_value": True})):
                m.enter_context(patch.object(owner, name, **opts))
            mv = kind == "mv"
            with redirect_stdout(io.StringIO()):
                wr.render_h3_videos(WF / ("h3_pika_ref2va_mv_api.json" if mv else "h3_pika_ref2va_api.json"),
                                    [shot], frames, output, project=project, video_mode="pika_ref2va",
                                    reference_audio_path=song if mv else None,
                                    reference_audio_relation=(h3.pika_mv_audio_relations([shot], [seconds], comfy.FPS)
                                                              if mv else "reference"))
            director = next(n for n in recorded[0][1].values() if n["class_type"] == "MiniMaxH3Director")
            seg = json.loads(director["inputs"]["timeline_data"])["segments"][0]
            text = seg["prompt"]
            # The physical audio input and all six prompt fields must agree.
            self.assertEqual(bool(seg.get("refAudios")), "<Audio 1>" in text)
            self.assertEqual([l.rstrip(":") for l in text.splitlines() if l.endswith(":")],
                             ["subject_definitions", "summary", "retention_analysis", "detailed_description"])
            self.assertIn("overall_soundscape:", text)
            self.assertIn("non_diegetic_music:", text)
            assembled = []
            def capture(*a, **kw):
                result = h3.build_pika_ref2va_prompt(*a, **kw)
                assembled.append(result)
                return result
            with patch.object(validation, "build_pika_ref2va_prompt", side_effect=capture), \
                 patch.object(prompt_lint.shot_video, "build_pika_ref2va_prompt", side_effect=capture), \
                 redirect_stdout(io.StringIO()):
                validation.validate_project(project, prompt_lint="warn", video_mode="pika_ref2va",
                                            production_kind=kind)
            self.assertEqual(len(assembled), 2)
            for preview in assembled:
                for token in ("<Audio 1>", "fully_copy", "partially_copy", "(S1)", "sings", "lips closed"):
                    self.assertEqual(token in text, token in preview, token)
            return text

    def test_comic_spoken_layer_drives_only_current_character(self):
        p = self.prompt()
        self.assertIn("<Audio 1>: partially_copy", p)
        self.assertIn("reference generation + audio reuse", p)
        self.assertIn("<Subject 1> (S1) speaks", p)
        self.assertIn("Anyone else in the frame listens with lips closed", p)
        self.assertNotIn("fully_copy", p)

    def test_comic_post_mixed_narrator_never_claims_recording_is_attached(self):
        p = self.prompt(speaker="Narrator", lip_sync=False)
        self.assertIn("off-screen voiceover is added in post-production", p)
        self.assertIn("lips closed", p)
        for token in ("<Audio 1>", "<d>", "(S1)"):
            self.assertNotIn(token, p)

    def test_mv_visible_singer_reuses_supplied_complete_shot_audio(self):
        p = self.prompt("mv")
        self.assertIn("<Audio 1>: fully_copy", p)
        self.assertIn("<Subject 1> (S1) sings", p)
        self.assertNotIn("add room", p)
        self.assertNotIn("second score", p)
        self.assertIn("no additional score", p)

    def test_mv_explicit_no_sync_with_visible_performer_is_a_soundtrack_cue(self):
        p = self.prompt("mv", lip_sync=False)
        self.assertIn("<Audio 1>: fully_copy", p)
        self.assertIn("cue belongs to the recording alone", p)
        self.assertIn("lips closed", p)
        self.assertNotIn("(S1)", p)
        self.assertNotIn("off-screen singer", p)

    def test_mv_identified_offscreen_vocalist_is_not_a_nameless_soundtrack_cue(self):
        p = self.prompt("mv", speaker="B", lip_sync=False)
        self.assertIn("off-screen singer (S1)", p)
        self.assertIn("lips closed", p)
        self.assertNotIn("<Subject 1> (S1)", p)

    def test_instrumental_interval_with_actual_audio_defines_it_without_a_speaker(self):
        p = self.prompt("mv", line="", speaker="", lip_sync=False, cast=[], song_vocals=False)
        self.assertIn("<Audio 1>: fully_copy", p)
        for token in ("<d>", "(S1)", "<Subject 1>"):
            self.assertNotIn(token, p)

    def test_empty_frame_without_audio_has_no_fabricated_speaker_or_track(self):
        p = self.prompt("comic", line="", speaker="", lip_sync=False, cast=[])
        for token in ("<d>", "(S1)", "<Subject 1>", "<Audio 1>"):
            self.assertNotIn(token, p)

    def test_external_reference_only_and_unattached_marker_do_not_request_copy(self):
        kwargs = dict(narration="测试", speaker="B", onscreen_speaker="A", sync_visible=False)
        p = h3.build_pika_ref2va_prompt("Still.", audio_reference=True, **kwargs)
        self.assertIn("<Audio 1>: reference", p)
        self.assertIn("says in an off-screen voiceover", p)
        self.assertNotIn("audio reuse", p)
        self.assertNotIn("heard from <Audio 1>", p)
        self.assertNotIn("Match this person", p)
        self.assertIn("not the source words, signal or timing", p)
        visible = h3.build_pika_ref2va_prompt("Still.", audio_reference=True, narration="目标文本")
        self.assertIn("timbre only", visible)
        self.assertNotIn("vocal syllables and pauses in <Audio 1>", visible)
        p = h3.build_pika_ref2va_prompt("Still.", audio_relation="fully_copy", **kwargs)
        self.assertNotIn("<Audio 1>", p)
        self.assertNotIn("audio reuse", p)


    def test_mv_entry_passes_same_existing_track_to_both_render_paths_and_mux(self):
        for review in (False, True):
            with self.subTest(review=review), tempfile.TemporaryDirectory() as tmp, ExitStack() as m:
                root = Path(tmp)
                song = root / "existing.flac"
                song.write_bytes(b"opaque fixture")
                project = {"review": {"enabled": review}, "h3_backend": "pika_h3_ref2va",
                           "music": {"duration": 4, "lyrics": "[Instrumental]"},
                           "shots": [{"shot_id": 1, "duration": 4, "h3_motion_prompt": "Leaves drift."}]}
                (root / "project.json").write_text(json.dumps(project), encoding="utf-8")
                m.enter_context(patch.object(run_mv.sys, "argv", ["ai_studio.cli.run_mv", str(root)]))
                m.enter_context(patch("builtins.input", return_value=""))
                m.enter_context(patch("ai_studio.core.review.mv.check_review"))
                for name, result in (("step1_generate_song", True), ("step1c_qc_song", None),
                                     ("step1b_prepare", (song, [4.0])), ("render_keyframes", {1: "success"})):
                    m.enter_context(patch.object(run_mv, name, return_value=result))
                render = m.enter_context(patch.object(run_mv, "render_h3_videos", return_value={1: "success"}))
                mux = m.enter_context(patch.object(run_mv, "step4_compose"))
                with redirect_stdout(io.StringIO()):
                    run_mv._legacy_main()
                self.assertEqual(render.call_args.kwargs["reference_audio_path"], song)
                self.assertEqual(render.call_args.kwargs["reference_audio_relation"], {1: "partially_copy"})
                self.assertEqual(mux.call_args.args[4], song)

    def test_mv_offgrid_or_capped_or_truncated_audio_is_only_partially_reused(self):
        for duration in (4.0, 25., 124/24 - .01):
            with self.subTest(seconds=duration):
                p = self.prompt("mv", seconds=duration)
                self.assertIn("<Audio 1>: partially_copy", p)
                self.assertNotIn("fully_copy", p)
                self.assertIn("without additional layers", p)
                self.assertIn("no additional score", p)

    def test_even_grid_aligned_mv_length_is_partial_if_frame_rounded_start_shifted(self):
        rows = [{"shot_id": 1}, {"shot_id": 2}, {"shot_id": 3}]
        self.assertEqual(h3.pika_mv_audio_relations(rows, [4.02, 124/24, 4.03], 24)[2],
                         "partially_copy")
        self.assertEqual(h3.pika_mv_audio_relations(rows, [4, 124/24, 4], 24)[2],
                         "fully_copy")
