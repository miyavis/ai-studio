"""Resolve per-shot timing, approved inputs, prompt and cache identity."""

from pathlib import Path
from dataclasses import dataclass
from ai_studio.core.comfy import client as comfy
from ai_studio.core.cache import voice as voice_cache
from ai_studio.core.comfy.h3_grid import h3_frames_for_duration
from ai_studio.core.director.dialogue import require_legacy_dialogue_safe
from ai_studio.core.prompts.h3 import DEFAULT_MUSIC, DEFAULT_SOUNDSCAPE, build_fl2va_prompt, build_i2va_prompt, build_pika_ref2va_prompt, first_frame_clause, has_song_vocals, resolve_shot_cast, resolve_voice_mode
from ai_studio.core.cache.render import file_signature, fingerprint, stable_seed
from .image_plan import _is_anchor_shot
from .mv_frame_inputs import MVFrameProof, capture_mv_frames


@dataclass(frozen=True)
class ShotPlan:
  prompt: str
  seed: int
  frames: int
  requested_frames: int
  duration: float
  effective_duration: float
  opening: Path
  tail: Path
  identity_reference: bool
  audio_source: Path | None
  audio_offset: float
  refine: bool
  refine_scope: str
  fingerprint: str
  quality: dict
  visual_only: bool = False
  frame_proof: MVFrameProof | None = None


def plan_shot(shot, *, project, dur, video_mode, keyframes_dir, out_dir, quality_store,
              character_anchor, character_ref_path, identity_image_sig, wf_sig, refine_sig,
              reference_audio_path, reference_audio_relation, shot_audio_offset, mv_soundtrack_signature="",
              mv_frame_proof=None, quiet=False):
  """Build the shot before any upload or queue submission."""
  require_legacy_dialogue_safe([shot])
  from ai_studio.core.asset_tasks.gate import require_legacy_asset_tasks_safe
  require_legacy_asset_tasks_safe(project)
  sid = shot["shot_id"]
  climax = shot.get("is_climax", False)
  refine_scope = str(comfy.REFINE_CFG.get("apply_to", "climax")).lower()
  refine_enabled = video_mode != "pika_ref2va" and bool(comfy.REFINE_CFG.get("enabled", True)) and (
      refine_scope == "all" or (refine_scope == "climax" and climax)
  )
  raw_prompt = shot["h3_motion_prompt"]
  proj = project or {}
  visual_only = video_mode == "fl2va" and proj.get("mv_frame_mode") == "fl2va"
  if visual_only and not str(shot.get("keyframe_end_t2i_prompt") or "").strip():
    raise ValueError(f"shots[{sid}].keyframe_end_t2i_prompt is required")
  narration = str(shot.get("narration") or "").strip()
  voice_file = (
      voice_cache.matching_voice(out_dir / "tts", proj, shot)
      if not visual_only and narration and bool(proj.get("tts_enabled", True)) else None
  )
  speaker = str(shot.get("speaker") or "").strip()
  casting = resolve_shot_cast(proj, shot)
  voice_mode, onscreen_speaker, subject_visible = resolve_voice_mode(proj, shot, cast=casting)
  # Keep the declared primary identity (speaker if visible) separate from
  # the rest of the ensemble. Never substitute the project lead for a shot cast.
  shot_proj = casting.prompt_project(proj)
  raw_prompt = casting.motion_prompt(raw_prompt)
  fl2va = video_mode == "fl2va"
  pika_ref2va = video_mode == "pika_ref2va"
  pika_audio_source = None
  if pika_ref2va:
    if reference_audio_path and reference_audio_path.is_file():
      pika_audio_source = reference_audio_path
    elif narration and voice_mode == "r2v" and voice_file is not None:
      pika_audio_source = voice_file
  use_pika_audio_ref = pika_ref2va and pika_audio_source is not None
  if (
      pika_ref2va and voice_mode == "r2v" and narration
      and bool(proj.get("tts_enabled", True))
      and reference_audio_path is None and pika_audio_source is None
  ):
    raise RuntimeError(f"第 {sid:03d} 镜缺少 TTS 音频，Pika 无法用它驱动口型")
  native_dialogue = fl2va and not visual_only and bool(narration) and voice_mode == "r2v" and subject_visible
  if not quiet and native_dialogue and voice_file is not None:
    print(
        f"  -> 第 {sid:03d} 镜使用 H3 原生对白与口型；TTS 文件只作时长参考，不进入成片混音。"
    )
  elif not quiet and voice_file is not None and not use_pika_audio_ref:
    print(
        f"  [提示] 第 {sid:03d} 镜使用后期 TTS 配音（{speaker or '未标注'}），"
        "不驱动画面内口型。"
    )
  soundscape = proj.get("h3_soundscape") or DEFAULT_SOUNDSCAPE
  music = proj.get("h3_music") or DEFAULT_MUSIC
  composition = first_frame_clause(str(shot.get("keyframe_t2i_prompt") or ""))
  img_file = keyframes_dir / f"{sid:03d}.png"
  tail_file = keyframes_dir / f"{sid:03d}_end.png"
  if visual_only:
    mv_frame_proof = mv_frame_proof or capture_mv_frames(proj,shot,img_file,tail_file,out_dir/"review",quality_store)
    if (mv_frame_proof.shot["shot_id"] != sid or
        mv_frame_proof.opening != img_file.parent.resolve()/img_file.name or
        mv_frame_proof.tail != tail_file.parent.resolve()/tail_file.name):
      raise ValueError("MV 首尾帧证明与当前镜头不匹配")
    mv_frame_proof.require_current()
    img_sig,tail_sig = mv_frame_proof.digests
  else:
    img_sig = file_signature(img_file)
    tail_sig = file_signature(tail_file) if fl2va else ""
  if quality_store and not visual_only:
    from ai_studio.core.review.quality import approved_opening, digest
    approved_opening(quality_store, proj, shot, img_file)
    if fl2va:
      chosen = quality_store.selected("tail", sid)
      if not chosen or not tail_file.is_file() or digest(tail_file) != chosen["sha256"]:
        raise ValueError(f"第 {sid:03d} 镜尾帧未选择或正式文件已变化")
  main_character_visible = (
      _is_anchor_shot(shot, character_anchor) if character_anchor
      else ("cast" not in shot and not bool(shot.get("no_anchor")))
  )
  if quality_store:
    from ai_studio.core.review.quality import _uses_global_reference
    main_character_visible = _uses_global_reference(proj, shot)
  use_identity_reference = bool(
      pika_ref2va and subject_visible and main_character_visible
      and proj.get("pika_use_identity_reference", False)
      and identity_image_sig
      and identity_image_sig != img_sig
  )
  if quality_store and use_identity_reference and not quality_store.reference_approved(character_ref_path):
    raise ValueError("身份参考图尚未明确审核或内容已变化")
  effective_identity_sig = identity_image_sig if use_identity_reference else ""
  requested_frames = int(round(dur * comfy.FPS))
  target_frames = h3_frames_for_duration(dur, comfy.FPS)
  effective_duration = round(target_frames / comfy.FPS, 3)
  if fl2va:
    prompt = build_fl2va_prompt(
        raw_prompt, effective_duration, soundscape, music,
        style=str(proj.get("style_suffix") or ""),
        subject=casting.subject if subject_visible else "",
        narration=narration,
        speaker=speaker,
        emotion=str(shot.get("emotion_en") or shot.get("emotion") or ""),
        native_dialogue=native_dialogue, visual_only=visual_only,
        opening_description=str(shot.get("keyframe_t2i_prompt") or ""),
        ending_description=str(shot.get("keyframe_end_t2i_prompt") or ""),
    )
  elif pika_ref2va:
    relation = ("partially_copy" if reference_audio_path is None else
                reference_audio_relation.get(sid, "partially_copy")
                if isinstance(reference_audio_relation, dict) else reference_audio_relation)
    if relation == "fully_copy" and reference_audio_path is not None and target_frames != max(1, requested_frames):
      relation = "partially_copy"
    prompt = build_pika_ref2va_prompt(
        raw_prompt, shot_proj, soundscape, music,
        narration=narration,
        emotion=str(shot.get("emotion_en") or shot.get("emotion") or ""),
        speaker=speaker,
        onscreen_speaker=onscreen_speaker,
        subject_visible=subject_visible,
        composition=composition,
        duration=effective_duration,
        audio_reference=use_pika_audio_ref,
        # Only an exact final soundtrack window is a full copy. The MV
        # runner accounts for final-slot rounding, offset drift and EOF.
        audio_relation=relation,
        soundtrack_only=reference_audio_path is not None,
        sync_visible=voice_mode == "r2v",
        singing=reference_audio_path is not None and has_song_vocals(proj),
        identity_reference=use_identity_reference,
    )
  else:
    prompt = build_i2va_prompt(
        raw_prompt, soundscape, music,
        style=str(proj.get("style_suffix") or ""),
        subject=casting.subject if subject_visible else "",
        composition=composition,
    )
  if pika_ref2va and not img_file.is_file():
    raise RuntimeError(f"缺少 Pika Ref2VA 参考图：{img_file.name}，请先完成关键帧阶段")
  if fl2va and not tail_file.is_file():
    raise RuntimeError(f"缺少 FL2VA 尾帧：{tail_file.name}，请先完成尾帧阶段")
  if fl2va and not img_file.is_file():
    raise RuntimeError(f"缺少 FL2VA 首帧：{img_file.name}，请先完成首帧阶段")
  voice_sig = (
      fingerprint(
          file_signature(pika_audio_source),
          round(shot_audio_offset, 3) if pika_audio_source == reference_audio_path else 0,
          effective_duration,
      ) if use_pika_audio_ref and pika_audio_source is not None else ""
  )
  if visual_only:
    voice_sig = mv_soundtrack_signature  # Existing external soundtrack identity only; not a model input.
  audio_ref_offset = (
      shot_audio_offset
      if use_pika_audio_ref and pika_audio_source == reference_audio_path else 0.0
  )
  # Keep the serialized fingerprint slots stable for existing current-backend caches.
  seed = stable_seed(
      "video", sid, video_mode, prompt, dur, wf_sig, img_sig,
      effective_identity_sig, tail_sig,
      refine_sig, refine_enabled, voice_sig, False, native_dialogue,
      use_pika_audio_ref, audio_ref_offset, target_frames,
  )
  fp = fingerprint(
      "video", sid, video_mode, prompt, dur, wf_sig, img_sig,
      effective_identity_sig, tail_sig,
      refine_sig, refine_enabled, seed, voice_sig, False,
      use_pika_audio_ref, audio_ref_offset, native_dialogue, target_frames,
  )
  quality_params = {"prompt": prompt, "duration": dur, "effective_frames": target_frames,
                    "workflow": wf_sig, "image": img_sig, "tail": tail_sig,
                    "identity": effective_identity_sig, "audio": voice_sig, "mode": video_mode,
                    "refine": refine_sig, "input_fingerprint": fp}

  return ShotPlan(prompt, seed, target_frames, requested_frames, dur, effective_duration,
                  img_file, tail_file, use_identity_reference, pika_audio_source,
                  shot_audio_offset, refine_enabled, refine_scope, fp, quality_params, visual_only,mv_frame_proof)
