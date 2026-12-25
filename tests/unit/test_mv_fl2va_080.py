"""MV FL2VA is opt-in, endpoint-reviewed and uses only an existing soundtrack."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from tests.fixtures import legacy_mv as mv
from ai_studio.core.comfy.h3_backend import select_mv_backend
from ai_studio.core.comfy.runner.video_plan import plan_shot
from ai_studio.core.comfy.runner.video_bind import bind_shot
from ai_studio.core.project.schema import validate_project
from ai_studio.core.review.mv import approve, check_review
from ai_studio.core.review.quality import digest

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
    with self.assertRaises(RuntimeError):
      check_review([self.shot], self.root, review, "tails")
    approve([self.shot], self.root, review, "tails", [1])
    check_review([self.shot], self.root, review, "tails")
    self.assertEqual((review/"tails"/"001.ok").read_text(), digest(tail))
    tail.write_bytes(b"new")
    with self.assertRaises(RuntimeError):
      check_review([self.shot], self.root, review, "tails")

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

  def test_visual_graph_wires_two_images_rounded_timing_and_no_audio(self):
    first, tail = self.pair()
    plan = self.plan()
    graph = json.loads(mv.H3_FL2VA_WF_PATH.read_text(encoding="utf-8"))
    snapshots=[]
    def upload_frame(f):
      snapshots.append((f,f.read_bytes()))
      return f.name
    with patch("ai_studio.core.comfy.client.upload_image", side_effect=upload_frame) as upload:
      wf, _ = bind_shot(graph, plan, video_mode="fl2va", sid=1, label="MV",
                        task_type=graph["12"]["inputs"]["task_type"],
                        reference_audio_path=None, identity_name=None, identity_path=None)
    self.assertEqual([raw for _path,raw in snapshots],[first.read_bytes(),tail.read_bytes()])
    self.assertTrue(all(path not in (first,tail) for path,_raw in snapshots))
    g, d = wf["11"]["inputs"], wf["12"]["inputs"]
    self.assertEqual([wf[g[k][0]]["inputs"]["image"] for k in ("first_frame","last_frame")],
                     [path.name for path,_raw in snapshots])
    self.assertEqual(d["total_frames"], plan.frames)
    self.assertEqual(g["duration_sec"], plan.effective_duration)
    self.assertEqual((d["width"], d["height"]), (864,480))
    self.assertIn("Picture 2", d["global_prompt"])
    self.assertIn(self.shot["keyframe_end_t2i_prompt"],d["global_prompt"])
    self.assertNotIn("non_diegetic_music", d["global_prompt"])
    self.assertNotIn("overall_soundscape", d["global_prompt"])
    self.assertEqual(json.loads(d["timeline_data"])["output"]["audioMode"], "mute")
    self.assertNotIn("audio",wf["13"]["inputs"])

  def test_existing_track_is_explicit_project_local_or_silent(self):
    with self.assertRaisesRegex(ValueError,"source_file"):
      mv.mv_soundtrack(self.proj, self.root)
    self.assertIsNone(mv.mv_soundtrack(self.proj | {"compose":False}, self.root))
    track = self.root/"provided.wav"
    track.write_bytes(b"supplied track; not played")
    for name in ("../outside.wav",str(track.resolve()),"not-there.wav"):
      with self.assertRaises((ValueError, FileNotFoundError)):
        mv.mv_soundtrack(self.proj | {"music":{"source_file":name}}, self.root)
    self.assertEqual(mv.mv_soundtrack(self.proj | {"music":{"source_file":"provided.wav"}}, self.root),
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
      graph = json.loads(mv.H3_FL2VA_WF_PATH.read_text(encoding="utf-8"))
      group = graph["11"]["inputs"]
      if mutation == "one_loader":
        group["last_frame"] = group["first_frame"]
      elif mutation == "missing_loader":
        del group["last_frame"]
      else:
        graph["12"]["inputs"]["task_type"] = "i2v"
      with self.assertRaises(ValueError):
        validate_visual_graph(graph, 24)

  def test_av_template_rejected_before_upload(self):
    self.pair()
    graph = json.loads(mv.H3_FL2VA_WF_PATH.read_text(encoding="utf-8"))
    graph["13"]["inputs"]["audio"] = ["12",1]
    with patch("ai_studio.core.comfy.client.upload_image") as upload, self.assertRaises(ValueError):
      bind_shot(graph, self.plan(), video_mode="fl2va", sid=1, label="MV",
                task_type="fl2v",reference_audio_path=None,identity_name=None,identity_path=None)
    upload.assert_not_called()

  def test_cli_runs_image_then_tail_then_video_never_song_jobs(self):
    from contextlib import ExitStack
    import sys
    # Run the real stage orchestrator; only fake IO/generation/schema lint.
    with ExitStack() as ctx:
      def patched(name, **kw):
        return ctx.enter_context(patch(name, **kw))
      p = self.proj | {"compose":False, "review":{"enabled":False}}
      patched("sys.argv", new=["run_mv","fixture"])
      patched("sys.stdin", new=None)
      patched("tests.fixtures.legacy_mv.resolve_target_dir", return_value=self.root)
      patched("tests.fixtures.legacy_mv.load_json_tolerant", return_value=p)
      patched("tests.fixtures.legacy_mv.validate_project", side_effect=lambda project,*a,**k: project)
      patched("ai_studio.core.project.pipeline.validate_project", side_effect=lambda project,*a,**k: project)
      patched("tests.fixtures.legacy_mv.step1_generate_song", side_effect=AssertionError("unexpected audio generation"))
      patched("tests.fixtures.legacy_mv.step1c_qc_song", side_effect=AssertionError("unexpected audio job"))
      patched("tests.fixtures.legacy_mv.prepare_mv_graph", return_value=Mock())
      patched("ai_studio.core.comfy.runner.mv_visual_output.require_ffprobe")
      patched("tests.fixtures.legacy_mv._write_subtitles")
      stages = []
      def stage(name):
        return lambda *a,**k:(stages.append((name, a, k)) or {1:"success"})
      patched("tests.fixtures.legacy_mv.render_keyframes", side_effect=stage("opening"))
      patched("tests.fixtures.legacy_mv.render_tailframes", side_effect=stage("tail"))
      patched("tests.fixtures.legacy_mv.render_h3_videos", side_effect=stage("video"))
      mv._legacy_main()
    self.assertEqual([s[0] for s in stages], ["opening", "tail", "video"])
    self.assertEqual(stages[-1][1][0], mv.H3_FL2VA_WF_PATH)
    self.assertEqual(stages[-1][2]["video_mode"], "fl2va")
    self.assertIsNone(stages[-1][2]["reference_audio_path"])

  def frozen_template_fixture(self, on_check=None):
    path = self.root / "workflow.json"
    path.write_bytes(mv.H3_FL2VA_WF_PATH.read_bytes())
    caps = {"MiniMaxH3Director":{"input":{"required":{}}}}
    with patch("ai_studio.core.production.routing._live_checks", side_effect=on_check):
      frozen = mv.prepare_mv_graph(path, capabilities=caps)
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

  def test_changed_preflight_before_render_does_not_consult_cache_or_approvals(self):
    self.pair()
    path, frozen = self.frozen_template_fixture()
    path.write_bytes(path.read_bytes() + b" ")
    with patch("ai_studio.core.comfy.runner.video.plan_shot") as plan, \
         patch("ai_studio.core.review.quality.CandidateStore") as candidates, \
         patch("ai_studio.core.comfy.runner.video.render_cache.is_fresh") as fresh, \
         patch("ai_studio.core.comfy.client.queue_prompts") as queue:
      for quality in (False,True):
        with self.assertRaises(RuntimeError):
          mv.render_h3_videos(path, [self.shot], self.root,self.root,[4],
                              project=self.proj | {"quality":{"enabled":quality}},
                              video_mode="fl2va",preflighted_workflow=frozen)
    self.assertFalse(any(m.called for m in (plan,candidates,fresh,queue)))

  def test_template_change_during_binding_rejects_submission(self):
    self.pair()
    path, frozen = self.frozen_template_fixture()
    def bind(graph, *args, **kwargs):
      path.write_bytes(path.read_bytes() + b" ")
      return graph,None
    with patch("ai_studio.core.comfy.runner.video.bind_shot", side_effect=bind) as binding, \
         patch("ai_studio.core.comfy.runner.video.render_cache.is_fresh",return_value=False), \
         patch("ai_studio.core.comfy.client.queue_prompts") as queue:
      with self.assertRaises(RuntimeError):
        mv.render_h3_videos(path,[self.shot],self.root,self.root,[4],project=self.proj,
                            video_mode="fl2va",preflighted_workflow=frozen)
    binding.assert_called_once()
    queue.assert_not_called()

  def test_template_change_during_cache_probe_invalidates_current_run(self):
    self.pair()
    path, frozen = self.frozen_template_fixture()
    def probe(*args, **kwargs):
      path.write_bytes(path.read_bytes() + b" ")
      return True
    with patch("ai_studio.core.comfy.runner.video.render_cache.is_fresh",side_effect=probe) as fresh, \
         patch("ai_studio.core.comfy.client.queue_prompts") as queue:
      with self.assertRaises(RuntimeError):
        mv.render_h3_videos(path,[self.shot],self.root,self.root,[4],project=self.proj,
                            video_mode="fl2va",preflighted_workflow=frozen)
    fresh.assert_called_once()
    queue.assert_not_called()

  def test_template_change_during_wait_does_not_publish_results(self):
    self.pair()
    path, frozen = self.frozen_template_fixture()
    def wait(*a,**k):
      path.write_bytes(path.read_bytes() + b" ")
      return {1:{"status":"success","history":{}}}
    with patch("ai_studio.core.comfy.client.upload_image",side_effect=lambda p:p.name), \
         patch("ai_studio.core.comfy.client.queue_prompts",return_value={1:"fake_id"}) as queue, \
         patch("ai_studio.core.comfy.client.wait_for_all",side_effect=wait), \
         patch("ai_studio.core.comfy.runner.video.common._copy_videos") as copy, \
         patch("ai_studio.core.comfy.runner.video.record") as record:
      with self.assertRaises(RuntimeError):
        mv.render_h3_videos(path,[self.shot],self.root,self.root,[4],project=self.proj,
                            video_mode="fl2va",preflighted_workflow=frozen)
    queue.assert_called_once()
    copy.assert_not_called()
    record.assert_not_called()

  def test_only_silent_savevideo_graph_and_empty_timeline_sources(self):
    from ai_studio.core.comfy.runner.mv_endpoints import validate_visual_graph
    for mutation in ("no_save","preview_extra","save_wrong_source","videoClips",
                     "shots","keyframes","batchWorkspaces","global_audio"):
      graph=json.loads(mv.H3_FL2VA_WF_PATH.read_text(encoding="utf8"))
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

  def test_silent_output_probe_rejects_audio_and_missing_video(self):
    from ai_studio.core.comfy.runner.mv_visual_output import verify_silent_clip
    file=self.root/"mock.mp4"
    file.write_bytes(b"fixture")
    with patch("ai_studio.core.comfy.runner.mv_visual_output.ffprobe_bin",return_value="ffprobe"), \
         patch("ai_studio.core.comfy.runner.mv_visual_output.subprocess.run") as run:
      for codecs in (["audio","video"], ["audio"], [], ["subtitle"]):
        run.return_value.stdout=json.dumps({"format":{"format_name":"mov,mp4"},"streams":[{"codec_type":t,"codec_name":"h264","nb_frames":"24","disposition":{"attached_pic":0}} for t in codecs]})
        with self.assertRaises(RuntimeError):
          verify_silent_clip(file)
      run.return_value.stdout='{"format":{"format_name":"mov,mp4"},"streams":[{"codec_type":"video","codec_name":"h264","nb_frames":"24","disposition":{"attached_pic":0}}]}'
      verify_silent_clip(file)

  def test_audio_containing_history_never_replaces_formal_clip(self):
    from ai_studio.core.comfy.runner import video
    file=self.root/"mock.mp4";file.write_bytes(b"unexpected")
    formal=self.root/"shot_001.mp4";formal.write_bytes(b"previous approved")
    history={"outputs":{"14":{"videos":[{"filename":file.name}]}}}
    with patch("ai_studio.core.comfy.client.COMFY_OUTPUT_DIR", self.root), \
         patch("ai_studio.core.comfy.client.queue_prompts",return_value={1:"fake"}), \
         patch("ai_studio.core.comfy.client.wait_for_all",return_value={1:{"status":"success","history":history}}), \
         patch("ai_studio.core.comfy.runner.mv_visual_output.ffprobe_bin",return_value="ffprobe"), \
         patch("ai_studio.core.comfy.runner.mv_visual_output.subprocess.run",return_value=Mock(
                     stdout='{"format":{"format_name":"mov,mp4"},"streams":[{"codec_type":"video","codec_name":"h264","nb_frames":"24","disposition":{"attached_pic":0}},{"codec_type":"audio"}]}')), \
         patch("ai_studio.core.comfy.runner.video.record") as record:
      statuses={}
      video._collect([(1,json.loads(mv.H3_FL2VA_WF_PATH.read_text(encoding="utf8")),formal)],statuses,{1:"fingerprint"},{},None,"MV",self.root,
                     visual_mv=True)
    self.assertEqual(statuses,{1:"failed"})
    self.assertEqual(formal.read_bytes(),b"previous approved")
    record.assert_not_called()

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

  def test_visual_history_publishes_only_verified_copy_and_approved_candidates(self):
    from ai_studio.core.comfy.runner import video
    graph=json.loads(mv.H3_FL2VA_WF_PATH.read_text(encoding="utf8"))
    clip=self.root/"only.mp4";clip.write_bytes(b"fixture")
    formal=self.root/"shot_001.mp4"
    history={"outputs":{"14":{"videos":[{"filename":clip.name}]}}}
    for quality,tracks,expected in ((False,["video"],"success"),
                                    (True,["video"],"pending"),
                                    (True,["video","audio"],"failed")):
      key=1 if not quality else "v1"
      store=Mock() if quality else None
      with patch("ai_studio.core.comfy.client.COMFY_OUTPUT_DIR", self.root), \
           patch("ai_studio.core.comfy.client.queue_prompts",return_value={key:"fake"}), \
           patch("ai_studio.core.comfy.client.wait_for_all",return_value={key:{"status":"success","history":history}}), \
           patch("ai_studio.core.comfy.runner.mv_visual_output.ffprobe_bin",return_value="ffprobe"), \
           patch("ai_studio.core.comfy.runner.mv_visual_output.subprocess.run",return_value=Mock(
                        stdout=json.dumps({"format":{"format_name":"mov,mp4"},"streams":[{"codec_type":t,"codec_name":"h264","nb_frames":"24","disposition":{"attached_pic":0}} for t in tracks]}))), \
           patch("ai_studio.core.comfy.runner.video.record") as record:
        status={}
        video._collect([(key,graph,formal)],status,{1:"fp"},{key:(1,{}, {})},store,"MV",self.root,
                       visual_mv=True)
      self.assertEqual(status,{1:expected})
      if quality:
        self.assertEqual(store.save.called,expected=="pending")
      else:
        self.assertEqual(formal.read_bytes(),clip.read_bytes())
        record.assert_called_once()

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
    graph=json.loads(mv.H3_FL2VA_WF_PATH.read_text(encoding="utf8"))
    uploads=[]
    with patch("ai_studio.core.comfy.client.upload_image",side_effect=lambda p:(uploads.append(p.read_bytes()) or p.name)):
      with self.assertRaises((RuntimeError,ValueError)):
        bind_shot(graph,plan,video_mode="fl2va",sid=1,label="MV",task_type=graph["12"]["inputs"]["task_type"],
                  reference_audio_path=None,identity_name=None,identity_path=None)
    self.assertNotIn(b"not-approved",uploads)

  def test_review_disabled_still_uploads_only_snapshot_of_fingerprinted_bytes(self):
    first,tail=self.pair()
    plan=self.plan(project=self.proj | {"review":{"enabled":False}})
    graph=json.loads(mv.H3_FL2VA_WF_PATH.read_text(encoding="utf8"))
    observed=[]
    def upload(path):
      observed.append((path,path.read_bytes()))
      if len(observed)==1:
        tail.write_bytes(b"changed-mid-upload")
      return path.name
    with patch("ai_studio.core.comfy.client.upload_image",side_effect=upload):
      with self.assertRaises((RuntimeError,ValueError)):
        bind_shot(graph,plan,video_mode="fl2va",sid=1,label="MV",task_type=graph["12"]["inputs"]["task_type"],
                  reference_audio_path=None,identity_name=None,identity_path=None)
    self.assertEqual(observed[0][1],b"opening")
    self.assertNotEqual(observed[0][0],first)
    self.assertNotIn(b"changed-mid-upload",[data for _path,data in observed])

  def test_manual_second_shot_approval_invalidated_while_first_waits(self):
    first,tail=self.pair()
    two=self.shot | {"shot_id":2}
    first2=self.root/"002.png"
    tail2=self.root/"002_end.png"
    first2.write_bytes(b"opening2")
    tail2.write_bytes(b"tail2")
    review=self.root/"review"
    approve([self.shot,two],self.root,review,"images",[1,2])
    approve([self.shot,two],self.root,review,"tails",[1,2])
    proj=self.proj | {"review":{"enabled":True},"shots":[self.shot,two]}
    path,frozen=self.frozen_template_fixture()
    clip=self.root/"mock.mp4";clip.write_bytes(b"fixture")
    history={"outputs":{"14":{"videos":[{"filename":clip.name}]}}}
    def wait(*args,**kwargs):
      tail2.write_bytes(b"not-reviewed")
      return {1:{"status":"success","history":history}}
    uploads=[]
    with patch("ai_studio.core.comfy.client.COMFY_OUTPUT_DIR",self.root), \
         patch("ai_studio.core.comfy.client.upload_image",side_effect=lambda p:(uploads.append(p.read_bytes()) or p.name)), \
         patch("ai_studio.core.comfy.client.queue_prompts",return_value={1:"fake"}) as queue, \
         patch("ai_studio.core.comfy.client.wait_for_all",side_effect=wait), \
         patch("ai_studio.core.comfy.runner.mv_visual_output.verify_silent_clip"):
      self.assertEqual(mv.render_h3_videos(path,[self.shot],self.root,self.root,[4],project=proj,
                        video_mode="fl2va",preflighted_workflow=frozen),{1:"success"})
      try:
        result=mv.render_h3_videos(path,[two],self.root,self.root,[4],project=proj,
                                  video_mode="fl2va",preflighted_workflow=frozen)
      except (RuntimeError,ValueError):
        pass
      else:
        self.assertEqual(result,{2:"failed"})
    self.assertEqual(queue.call_count,1)
    self.assertNotIn(b"not-reviewed",uploads)

  def test_non_video_container_or_single_frame_rejected(self):
    from ai_studio.core.comfy.runner.mv_visual_output import verify_silent_clip
    clip=self.root/"mock.mp4";clip.write_bytes(b"fixture")
    base={"format":{"format_name":"mov,mp4,m4a,3gp,3g2,mj2"},
          "streams":[{"codec_type":"video","codec_name":"h264","nb_frames":"24",
                      "disposition":{"attached_pic":0}}]}
    with patch("ai_studio.core.comfy.runner.mv_visual_output.ffprobe_bin",return_value="ffprobe"), \
         patch("ai_studio.core.comfy.runner.mv_visual_output.subprocess.run") as run:
      for variant in ("png","one_frame","attached_picture","two_video"):
        data=json.loads(json.dumps(base))
        if variant=="png":
          data["format"]["format_name"]="png_pipe"
        elif variant=="one_frame":
          data["streams"][0]["nb_frames"]="1"
        elif variant=="attached_picture":
          data["streams"][0]["disposition"]["attached_pic"]=1
        else:
          data["streams"].append(data["streams"][0].copy())
        run.return_value.stdout=json.dumps(data)
        with self.assertRaises(RuntimeError,msg=variant):
          verify_silent_clip(clip)
      run.return_value.stdout=json.dumps(base)
      verify_silent_clip(clip)
      self.assertIn("-protocol_whitelist",run.call_args.args[0])

  def test_ffprobe_rejects_png_fixture_disguised_as_mp4(self):
    import base64
    from ai_studio.core.comfy.runner.mv_visual_output import ffprobe_bin,verify_silent_clip
    if not ffprobe_bin():
      self.skipTest("FFprobe not installed")
    path=self.root/"not-a-video.mp4"
    path.write_bytes(base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+nj1sAAAAASUVORK5CYII="))
    with self.assertRaises(RuntimeError):
      verify_silent_clip(path)

  def test_revoked_frame_marker_during_wait_or_cache_probe_never_accepts(self):
    self.pair()
    proj=self.proj | {"review":{"enabled":True}}
    review=self.root/"review"
    path,frozen=self.frozen_template_fixture()
    from ai_studio.core.comfy.runner.mv_frame_inputs import MVFrameChanged
    for cache_hit in (False,True):
      approve([self.shot],self.root,review,"images",[1])
      approve([self.shot],self.root,review,"tails",[1])
      def revoke(*args,**kwargs):
        (review/"tails"/"001.ok").unlink()
        return True if cache_hit else {1:{"status":"success","history":{}}}
      with patch("ai_studio.core.comfy.client.upload_image",side_effect=lambda p:p.name), \
           patch("ai_studio.core.comfy.runner.video.render_cache.is_fresh",side_effect=revoke if cache_hit else lambda *a,**k:False), \
           patch("ai_studio.core.comfy.runner.video.verify_silent_clip"), \
           patch("ai_studio.core.comfy.client.queue_prompts",return_value={1:"fake"}) as queue, \
           patch("ai_studio.core.comfy.client.wait_for_all",side_effect=revoke), \
           patch("ai_studio.core.comfy.runner.video.record") as record:
        with self.assertRaises(MVFrameChanged):
          mv.render_h3_videos(path,[self.shot],self.root,self.root,[4],project=proj,
                              video_mode="fl2va",preflighted_workflow=frozen)
      self.assertEqual(queue.called,not cache_hit)
      record.assert_not_called()

  def test_missing_container_frame_count_requires_ffprobe_count_frames(self):
    from ai_studio.core.comfy.runner.mv_visual_output import verify_silent_clip
    clip=self.root/"mock.mp4";clip.write_bytes(b"fixture")
    info={"format":{"format_name":"mov,mp4"},"streams":[{"codec_type":"video","codec_name":"hevc",
             "nb_frames":"N/A","disposition":{"attached_pic":0}}]}
    counted=json.loads(json.dumps(info));counted["streams"][0]["nb_read_frames"]="2"
    with patch("ai_studio.core.comfy.runner.mv_visual_output.ffprobe_bin",return_value="ffprobe"), \
         patch("ai_studio.core.comfy.runner.mv_visual_output.subprocess.run",side_effect=[
              Mock(stdout=json.dumps(info)),Mock(stdout=json.dumps(counted))]) as run:
      verify_silent_clip(clip)
      self.assertIn("-count_frames",run.call_args_list[-1].args[0])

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
