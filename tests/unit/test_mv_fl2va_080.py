"""MV FL2VA is opt-in, endpoint-reviewed and uses only an existing soundtrack."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from ai_studio.core.comfy.runner.mv_endpoints import mv_soundtrack, prepare_mv_graph

from ai_studio.core.comfy.h3_backend import select_mv_backend
from ai_studio.core.comfy.runner.video_plan import plan_shot
from ai_studio.core.comfy.runner.mv_frame_inputs import MVFrameChanged, capture_mv_frames
from ai_studio.core.project.schema import validate_project
from ai_studio.core.review.mv import approve
from ai_studio.core.review.quality import digest

H3_FL2VA_WF_PATH = Path(__file__).resolve().parents[2] / "workflows/video/production_mv_fl2va_api.json"

class MVEndpoints(unittest.TestCase):
  def setUp(self):
    tmp = tempfile.TemporaryDirectory()
    self.addCleanup(tmp.cleanup)
    self.root = Path(tmp.name)
    self.shot = dict(shot_id=1, keyframe_t2i_prompt="An empty chair in daylight.",
                     keyframe_end_t2i_prompt="A chair in shadow.", h3_motion_prompt="The blinds slowly close.")
    self.proj = dict(mv_frame_mode="fl2va", shots=[self.shot], review={"enabled":False})

  def plan(self, **kwargs):
    args = dict(project=self.proj, dur=4, video_mode="fl2va", keyframes_dir=self.root,
                out_dir=self.root, quality_store=None, character_anchor="lead",
                character_ref_path=self.root/"character.png", identity_image_sig="character",
                wf_sig="template-digest", refine_sig="refine-digest",
                reference_audio_path=None, reference_audio_relation={}, shot_audio_offset=0)
    return plan_shot(self.shot, **(args | kwargs))

  def pair(self):
    a, b = self.root/"001.png", self.root/"001_end.png"
    a.write_bytes(b"opening")
    b.write_bytes(b"tail")
    return a, b

  def test_routes_legacy_and_explicit(self):
    self.assertEqual(select_mv_backend({}, {})[1], "pika_ref2va")
    self.assertEqual(select_mv_backend({"h3_backend":"pi_h3_fl2va"}, {})[1], "i2va")
    self.assertEqual(select_mv_backend(self.proj, {"h3_backend":"pika"})[1], "fl2va")
    for changes in ({"h3_backend":"pika"}, {"mv_frame_mode":"typo"}):
      with self.assertRaises(ValueError):
        select_mv_backend(self.proj | changes, {})

  def test_missing_explicit_tail_is_invalid_for_mv_only(self):
    del self.shot["keyframe_end_t2i_prompt"]
    with self.assertRaisesRegex(ValueError, "keyframe_end_t2i_prompt"):
      validate_project(self.proj, camera_template="off", prompt_lint="off",
                       video_mode="fl2va", production_kind="mv")

  def test_missing_opening_or_tail_never_uses_character_reference(self):
    (self.root/"character.png").write_bytes(b"identity")
    first, tail = self.pair()
    tail.unlink()
    with self.assertRaisesRegex(RuntimeError, "001_end.png"):
      self.plan()
    tail.write_bytes(b"tail")
    first.unlink()
    with self.assertRaisesRegex(RuntimeError, "001.png"):
      self.plan()

  def test_approved_tail_must_match_promoted_bytes(self):
    first, tail = self.pair()
    choices = {"image":{"sha256":digest(first)}, "tail":{"sha256":digest(tail)}}
    store = Mock()
    store.selected.side_effect = lambda stage, sid: choices[stage]
    self.plan(quality_store=store)
    tail.write_bytes(b"modified")
    with self.assertRaises(ValueError):
      self.plan(quality_store=store)

  def test_manual_tail_approval_uses_tail_not_opening_digest(self):
    first, tail = self.pair()
    review = self.root/"reviews"
    project = {"review": {"enabled": True}}
    approve([self.shot], self.root, review, "images", [1])
    with self.assertRaises(RuntimeError):
      capture_mv_frames(project, self.shot, first, tail, review)
    approve([self.shot], self.root, review, "tails", [1])
    proof = capture_mv_frames(project, self.shot, first, tail, review)
    self.assertEqual(proof.digests, (digest(first), digest(tail)))
    self.assertEqual((review/"tails"/"001.ok").read_text(), digest(tail))
    tail.write_bytes(b"new")
    with self.assertRaises(MVFrameChanged):
      proof.require_current()
    with self.assertRaises(ValueError):
      capture_mv_frames(project, self.shot, first, tail, review)

  def test_each_endpoint_duration_and_motion_invalidate_cache(self):
    first, tail = self.pair()
    values = [self.plan().fingerprint]
    for target in [first, tail]:
      target.write_bytes(b"changed")
      values.append(self.plan().fingerprint)
    for key in ["keyframe_t2i_prompt", "keyframe_end_t2i_prompt"]:
      self.shot[key] += " A blue scarf."
      values.append(self.plan().fingerprint)
    self.shot["h3_motion_prompt"] += " A shadow settles."
    values.extend([self.plan().fingerprint, self.plan(dur=5).fingerprint])
    self.assertEqual(len(set(values)), len(values))

  def test_existing_track_is_explicit_project_local_or_silent(self):
    with self.assertRaisesRegex(ValueError,"source_file"):
      mv_soundtrack(self.proj, self.root)
    self.assertIsNone(mv_soundtrack(self.proj | {"compose":False}, self.root))
    track = self.root/"provided.wav"
    track.write_bytes(b"supplied track; not played")
    for name in ("../outside.wav",str(track.resolve()),"not-there.wav"):
      with self.assertRaises((ValueError, FileNotFoundError)):
        mv_soundtrack(self.proj | {"music":{"source_file":name}}, self.root)
    self.assertEqual(mv_soundtrack(self.proj | {"music":{"source_file":"provided.wav"}}, self.root),
                     track.resolve())

  def test_endpoint_slot_limits_use_actual_final_edit_rounding(self):
    from ai_studio.core.comfy.runner.mv_endpoints import validate_mv_slots
    validate_mv_slots([1, 8], 24)
    for durations in ([0.08,0.08,0.065], [40]):
      with self.assertRaises(ValueError):
        validate_mv_slots(durations, 24)

  def test_endpoint_graph_cannot_reuse_one_image_or_fall_back_to_i2v(self):
    from ai_studio.core.comfy.runner.mv_endpoints import validate_visual_graph
    for mutation in ("one_loader", "missing_loader", "wrong_task"):
      graph = json.loads(H3_FL2VA_WF_PATH.read_text(encoding="utf-8"))
      group = graph["11"]["inputs"]
      if mutation == "one_loader":
        group["last_frame"] = group["first_frame"]
      elif mutation == "missing_loader":
        del group["last_frame"]
      else:
        graph["12"]["inputs"]["task_type"] = "i2v"
      with self.assertRaises(ValueError):
        validate_visual_graph(graph, 24)

  def frozen_template_fixture(self, on_check=None):
    path = self.root / "workflow.json"
    path.write_bytes(H3_FL2VA_WF_PATH.read_bytes())
    caps = {"MiniMaxH3Director":{"input":{"required":{}}}}
    with patch("ai_studio.core.production.routing._live_checks", side_effect=on_check):
      frozen = prepare_mv_graph(path, capabilities=caps)
    return path, frozen

  def test_preflighted_snapshot_hash_and_graph_derive_from_same_bytes(self):
    from ai_studio.core.cache.render import workflow_signature
    path, frozen = self.frozen_template_fixture()
    self.assertEqual(frozen.signature, workflow_signature(path))
    graph = frozen.graph()
    original = graph["12"]["inputs"]["task_type"]
    graph["12"]["inputs"]["task_type"] = "i2v"
    self.assertEqual(frozen.graph()["12"]["inputs"]["task_type"], original)

  def test_graph_edited_while_preflighting_rejected(self):
    def edit(*args):
      path = self.root / "workflow.json"
      path.write_bytes(path.read_bytes() + b" ")
    with self.assertRaises(RuntimeError):
      self.frozen_template_fixture(edit)

  def test_only_silent_savevideo_graph_and_empty_timeline_sources(self):
    from ai_studio.core.comfy.runner.mv_endpoints import validate_visual_graph
    for mutation in ("no_save","preview_extra","save_wrong_source","videoClips",
                     "shots","keyframes","batchWorkspaces","global_audio"):
      graph=json.loads(H3_FL2VA_WF_PATH.read_text(encoding="utf8"))
      director=graph["12"]["inputs"]
      timeline=json.loads(director["timeline_data"])
      if mutation == "no_save":
        graph["14"]={"class_type":"PreviewAny","inputs":{"source":["13",0]}}
      elif mutation == "preview_extra":
        graph["99"]={"class_type":"PreviewAny","inputs":{"source":["12",0]}}
      elif mutation == "save_wrong_source":
        graph["14"]["inputs"]["video"]=["12",0]
      elif mutation == "global_audio":
        timeline["global"]["audioRefs"]=[{"fileName":"example.wav"}]
      else:
        timeline[mutation]=[{"fileName":"external.mp4"}]
      director["timeline_data"]=json.dumps(timeline)
      with self.assertRaises(ValueError,msg=mutation):
        validate_visual_graph(graph,24)

  def test_soundtrack_snapshot_same_size_changed_bytes_or_timing(self):
    from ai_studio.core.comfy.runner.mv_endpoints import freeze_mv_soundtrack
    track=self.root/"existing.wav"
    track.write_bytes(b"123")
    with patch("ai_studio.core.comfy.runner.mv_endpoints.media_dur",return_value=9.0) as probe:
      frozen=freeze_mv_soundtrack(track,24)
      self.assertEqual(frozen.duration,9.0)
      frozen.require_current(track,24)
      probe.return_value=9.03
      with self.assertRaises(RuntimeError):
        frozen.require_current(track,24)
      probe.return_value=9.0
      track.write_bytes(b"321")
      with self.assertRaises(RuntimeError):
        frozen.require_current(track,24)

  def test_soundtrack_identity_changes_video_approval_fingerprint_without_audio_input(self):
    self.pair()
    a=self.plan(mv_soundtrack_signature="old")
    b=self.plan(mv_soundtrack_signature="new")
    self.assertNotEqual(a.fingerprint,b.fingerprint)
    self.assertIsNone(a.audio_source)
    self.assertIsNone(b.audio_source)

  def test_tail_swapped_after_candidate_approval_never_uploads_unapproved_bytes(self):
    first,tail=self.pair()
    store=Mock()
    approved={"image":{"sha256":digest(first)},"tail":{"sha256":digest(tail)}}
    store.selected.side_effect=lambda stage,sid:approved[stage]
    plan=self.plan(quality_store=store)
    tail.write_bytes(b"not-approved")
    uploads=[]
    with self.assertRaises(MVFrameChanged):
      plan.frame_proof.upload(lambda p: uploads.append(p.read_bytes()) or p.name)
    self.assertNotIn(b"not-approved",uploads)

  def test_review_disabled_still_uploads_only_snapshot_of_fingerprinted_bytes(self):
    first,tail=self.pair()
    plan=self.plan(project=self.proj | {"review":{"enabled":False}})
    observed=[]
    def upload(path):
      observed.append((path,path.read_bytes()))
      if len(observed)==1:
        tail.write_bytes(b"changed-mid-upload")
      return path.name
    with self.assertRaises(MVFrameChanged):
      plan.frame_proof.upload(upload)
    self.assertEqual(observed[0][1],b"opening")
    self.assertNotEqual(observed[0][0],first)
    self.assertNotIn(b"changed-mid-upload",[data for _path,data in observed])

  def test_off_grid_silent_clip_retains_first_and_last_at_delivery(self):
    import subprocess
    from ai_studio.core.media.utils import concat_video_segments, ffmpeg_bin, run_ffmpeg, FPS
    if not ffmpeg_bin():
      self.skipTest("FFmpeg is not installed")
    # Distinct first/last pixels: cutting instead of retiming would lose blue.
    src = self.root/"shot_001.mp4"
    filt = (f"color=black:s=32x32:r={FPS},drawbox=color=red:t=fill:enable='eq(n,0)',"
            "drawbox=color=blue:t=fill:enable='eq(n,38)'")
    run_ffmpeg(["-v","error","-f","lavfi","-i",filt,"-frames:v","39","-an",
                "-c:v","libx264","-pix_fmt","yuv420p",str(src)])
    tmp=self.root/"segments"
    concat_video_segments([self.shot],[24], self.root,tmp,(32,32),preserve_endpoints=True)
    rgb=subprocess.run([ffmpeg_bin(),"-v","error","-i",str(tmp/"c000.mp4"),
                        "-f","rawvideo","-pix_fmt","rgb24","-"],check=True,capture_output=True).stdout
    self.assertEqual(len(rgb),24*32*32*3)
    self.assertGreater(rgb[0],200)
    self.assertGreater(rgb[-1],200)
    self.assertLess(rgb[-3],40)
