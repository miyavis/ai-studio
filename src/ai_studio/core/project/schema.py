"""Lightweight validation for project.json files; no third-party dependency."""
from __future__ import annotations

import json
import math
import re
from pathlib import Path
from ai_studio.paths import REPO_ROOT
from typing import Any

from ai_studio.core.prompts.h3 import (
    build_fl2va_prompt,
    build_pika_ref2va_prompt,
    build_r2va_prompt,
    first_frame_clause,
    pika_preflight_audio, pika_planned_relations,
    resolve_shot_cast,
    locked_off_phrases,
    normalize_camera_terms,
    resolve_voice_mode,
    _timeline_body,
    tailframe_prompt,
)
from ai_studio.core.prompts.lint import (
    SPEECH_SECONDS_PER_CHAR,
    _estimate_speech_seconds,
    enforce,
    lint_project,
    song_timed_lines,
)

BASE_DIR = REPO_ROOT

# Trailing silence tolerated before a dialogue shot is reported as dead air.
DEAD_AIR_TOLERANCE_SEC = 1.2
# Official Ref2VA guidance asks for 350-500 English words in detailed_description.
REF2VA_MIN_WORDS = 350

_SPEECH_VERBS = re.compile(
    r"\b(speaks?|says?|speaking|talking|whispers?|shouts?|sings?|singing)\b", re.IGNORECASE
)
_CJK_RE = re.compile(r"[\u4e00-\u9fff]")


def _positive_number(value: Any, label: str) -> float:
  if isinstance(value, bool):
    raise ValueError(f"{label} 必须是有限的正数")
  try:
    number = float(value)
  except (TypeError, ValueError) as exc:
    raise ValueError(f"{label} 必须是有限的正数") from exc
  if not math.isfinite(number) or number <= 0:
    raise ValueError(f"{label} 必须是有限的正数")
  return number


def _load_lint_cfg() -> dict:
  path = BASE_DIR / "config.json"
  if not path.exists():
    return {}
  try:
    return (json.loads(path.read_text(encoding="utf-8-sig")) or {}).get("lint") or {}
  except Exception:
    return {}


def _sentences(text: str) -> list[str]:
  return [s.strip() for s in re.split(r"(?<=[.!?])\s+", text or "") if s.strip()]


def _lint_camera(project: dict, shots: list, source: str, mode: str) -> None:
  """Flag obsolete locked-camera boilerplate without requiring camera movement."""
  if mode == "off":
    return
  problems: list[str] = []
  for shot in shots:
    sid = shot.get("shot_id")
    motion = str(shot.get("h3_motion_prompt") or "")
    phrases = locked_off_phrases(motion)
    if phrases:
      problems.append(
          f"shots[{sid}].h3_motion_prompt 含锁机位模板（{'; '.join(phrases)}）"
      )
  if not problems:
    return
  message = f"{source}: 运镜校验未通过 —— " + "；".join(problems)
  if mode == "warn":
    print(f"  [警告] {message}")
    return
  raise ValueError(
      message
      + "。请把旧式锁机位描述改成官方词 Static Shot，或仅在有明确构图目的时描述运镜；"
        "也可把 config.json 的 lint.camera_template 改为 \"warn\" 临时放行。"
  )


def _detail_words(prompt: str) -> int:
  body = prompt.split("detailed_description:", 1)[-1]
  body = body.split("overall_soundscape:", 1)[0]
  return len(re.findall(r"[A-Za-z][A-Za-z'-]*", body))


def measure_voice_durations(tts_dir: Path | str | None) -> dict[int, float]:
  """实测每镜配音时长（秒）。找不到配音文件的镜号不会出现在结果里。"""
  if not tts_dir:
    return {}
  folder = Path(tts_dir)
  if not folder.is_dir():
    return {}
  from ai_studio.core.media.utils import media_dur

  measured: dict[int, float] = {}
  for path in sorted(folder.glob("voice_*.*")):
    match = re.match(r"voice_(\d+)", path.stem)
    if not match:
      continue
    seconds = media_dur(path)
    if seconds > 0:
      measured[int(match.group(1))] = seconds
  return measured


def _lint_shots(project: dict, shots: list, source: str,
                voice_durations: dict[int, float] | None = None,
                video_mode: str | None = None, production_kind: str | None = None) -> None:
  """Soft checks: repeated boilerplate, off-screen speech, dead air."""
  measured = voice_durations or {}
  sung_lines = song_timed_lines(project)
  plans = pika_planned_relations(project, production_kind) if video_mode == "pika_ref2va" else {}

  counts: dict[str, list] = {}
  for shot in shots:
    sid = shot.get("shot_id")
    motion = str(shot.get("h3_motion_prompt") or "")
    for sentence in _sentences(motion):
      key = re.sub(r"\s+", " ", sentence.lower())
      if len(key) < 12:
        continue
      counts.setdefault(key, []).append(sid)

    speaker = str(shot.get("speaker") or "").strip()
    narration = str(shot.get("narration") or "").strip()
    casting = resolve_shot_cast(project, shot)
    voice_mode, onscreen, subject_visible = resolve_voice_mode(project, shot, cast=casting)
    shot_project = casting.prompt_project(project)
    shot_motion = casting.motion_prompt(motion)
    if speaker and speaker != onscreen and narration and _SPEECH_VERBS.search(motion):
      print(
          f"  [警告] {source}: shots[{sid}] 的说话人是 {speaker}（画外），"
          f"但 h3_motion_prompt 写了画面内说话动作，口型会与台词错位。"
      )

    emotion = str(shot.get("emotion") or "").strip()
    if (
        voice_mode == "r2v"
        and emotion
        and _CJK_RE.search(emotion)
        and not str(shot.get("emotion_en") or "").strip()
    ):
      print(
          f"  [警告] {source}: shots[{sid}].emotion 是中文（{emotion}），"
          f"H3 Ref2VA 的提示词正文需为英文，请补 emotion_en（英文语气描述）。"
      )

    if narration and "duration" in shot and (measured.get(sid) or narration not in sung_lines):
      duration = float(shot["duration"])
      est_sec, desc = _estimate_speech_seconds(narration)
      voice = measured.get(sid)
      if voice:
        estimate, basis = voice, "实测配音"
      else:
        estimate, basis = est_sec, f"{desc}估算"
      if duration > estimate + DEAD_AIR_TOLERANCE_SEC:
        print(
            f"  [警告] {source}: shots[{sid}] 台词（{basis}）{estimate:.1f}s，"
            f"镜长 {duration:.1f}s，尾部约 {duration - estimate - DEAD_AIR_TOLERANCE_SEC:.1f}s 空档。"
        )

    lip_sync = shot.get("lip_sync")
    if isinstance(lip_sync, bool):
      if lip_sync and not narration:
        raise ValueError(
            f"{source}: shots[{sid}].lip_sync=true 但没有 narration，无法做口型。"
        )
      if lip_sync and casting.members == ():
        raise ValueError(
            f"{source}: shots[{sid}].lip_sync=true 但 cast=[]（空镜），无法对口型。"
        )
      if lip_sync and speaker and speaker != onscreen:
        raise ValueError(
            f"{source}: shots[{sid}].lip_sync=true 但 speaker={speaker} 不是画内角色"
            f"（onscreen_speaker={onscreen}），画外音不能驱动口型。"
        )
      if lip_sync and casting.members is None and not subject_visible:
        raise ValueError(
            f"{source}: shots[{sid}].lip_sync=true 但该镜是 no_anchor（画面里没有画内角色），"
            "无法对口型。"
        )

    pika_ref2va = str(video_mode or "").lower() == "pika_ref2va"
    pika_audio = pika_preflight_audio(project, shot, voice_mode, production_kind, plans) if pika_ref2va else {}
    if (
        pika_ref2va and lip_sync is True and not project.get("tts_enabled", True)
        and not pika_audio["audio_reference"]
    ):
      raise ValueError(
          f"{source}: shots[{sid}].lip_sync=true 但 tts_enabled=false；"
          "Pika Ref2VA 需要该镜 TTS 音频作为口型参考。"
      )

    if pika_ref2va:
      prompt = build_pika_ref2va_prompt(
          shot_motion, shot_project,
          narration=narration,
          emotion=str(shot.get("emotion_en") or emotion),
          speaker=speaker,
          onscreen_speaker=onscreen,
          subject_visible=subject_visible,
          composition=first_frame_clause(str(shot.get("keyframe_t2i_prompt") or "")),
          duration=float(shot.get("duration") or 5.0),
          **pika_audio,
      )
      words = _detail_words(prompt)
      if words < REF2VA_MIN_WORDS:
        print(
            f"  [警告] {source}: shots[{sid}] 的 Pika Ref2VA detailed_description 只有 {words} 词"
            f"（官方完整参考生成通常建议 {REF2VA_MIN_WORDS}–500 词），建议补充与本镜相关的主体、构图、动作或环境细节。"
        )
    elif (
        voice_mode == "r2v"
        and str(video_mode or "").lower() not in ("fl2va", "i2va")
    ):
      prompt = build_r2va_prompt(
          shot_motion, shot_project,
          narration=narration,
          emotion=str(shot.get("emotion_en") or emotion),
          speaker=speaker,
          onscreen_speaker=onscreen,
          subject_visible=subject_visible,
          composition=first_frame_clause(str(shot.get("keyframe_t2i_prompt") or "")),
      )
      words = _detail_words(prompt)
      if words < REF2VA_MIN_WORDS:
        print(
            f"  [警告] {source}: shots[{sid}] 的 r2v detailed_description 只有 {words} 词"
            f"（官方 Ref2VA 完整重写建议 {REF2VA_MIN_WORDS}–500 词），细节偏薄，"
            "建议在 h3_motion_prompt 里补足主体动作、构图层次与环境细节。"
        )

  for key, sids in counts.items():
    if len(sids) >= 3:
      print(
          f"  [警告] {source}: 同一句式在 {len(sids)} 个镜头重复（{', '.join(str(s) for s in sids)}）："
          f"「{key[:60]}…」，镜头会读起来像同一段模板。"
      )


def _validate_fl2va_shots(project: dict, shots: list, source: str) -> None:
  """Check both endpoint-image prompts and a usable transition prompt per shot."""
  for shot in shots:
    sid = shot.get("shot_id")
    first = shot.get("keyframe_t2i_prompt")
    if not isinstance(first, str) or not first.strip():
      raise ValueError(
          f"{source}: shots[{sid}].keyframe_t2i_prompt 必须提供 FL2VA 首帧画面描述。"
      )
    if "keyframe_end_t2i_prompt" in shot and not isinstance(
        shot.get("keyframe_end_t2i_prompt"), str
    ):
      raise ValueError(
          f"{source}: shots[{sid}].keyframe_end_t2i_prompt 必须是字符串。"
      )
    end = tailframe_prompt(shot, project)
    motion = str(shot.get("h3_motion_prompt") or "").strip()
    duration = float(shot.get("duration", 5.0))
    prompt = build_fl2va_prompt(motion, duration)
    if not end.strip() or not motion:
      raise ValueError(
          f"{source}: shots[{sid}] 缺少 FL2VA 尾帧或首尾帧过渡描述。"
      )
    normalized_transition = _timeline_body(normalize_camera_terms(motion))
    required = ("Picture 1", "Picture 2", "integrated_multimodal_description:")
    if any(part not in prompt for part in required) or normalized_transition not in prompt:
      raise ValueError(
          f"{source}: shots[{sid}] 的 FL2VA 提示词未同时包含首帧、尾帧和完整过渡动作。"
      )


def validate_project(project: Any, source: str = "project.json",
                    camera_template: str | None = None,
                    voice_durations: dict[int, float] | None = None,
                    prompt_lint: str | None = None,
                    voice_presets: dict[str, str] | None = None,
                    video_mode: str | None = None, production_kind: str | None = None) -> dict:
  """Validate the common project/shot structure and return the original mapping.

  Validation is intentionally permissive about optional fields so older project
  files continue to work, while rejecting malformed structures and broken MV
  alignment rules before rendering.
  """
  if not isinstance(project, dict):
    raise ValueError(f"{source}: 根节点必须是 JSON 对象")
  shots = project.get("shots")
  if not isinstance(shots, list) or not shots:
    raise ValueError(f"{source}: shots 必须是非空数组")

  if video_mode is not None and isinstance(project.get("production"),dict) and ({"asset_tasks", "flow"} & project["production"].keys()):
    from ai_studio.core.asset_tasks.gate import require_legacy_asset_tasks_safe
    require_legacy_asset_tasks_safe(project)

  seen = set()
  durations = []
  narrated = 0
  for index, shot in enumerate(shots):
    label = f"{source}: shots[{index}]"
    if not isinstance(shot, dict):
      raise ValueError(f"{label} 必须是对象")
    sid = shot.get("shot_id")
    if isinstance(sid, bool) or not isinstance(sid, int) or sid < 1:
      raise ValueError(f"{label}.shot_id 必须是正整数")
    if sid in seen:
      raise ValueError(f"{label}.shot_id={sid} 重复")
    seen.add(sid)

    settings = shot.get("production")
    if isinstance(settings, dict) and "camera" in settings:
      from ai_studio.core.director.camera import normalize_camera
      try:
        normalize_camera(settings["camera"])
      except ValueError as exc:
        raise ValueError(f"{label}.production: {exc}") from exc

    if isinstance(settings, dict) and "continuity" in settings:
      from ai_studio.core.director.continuity import resolve_continuity
      try:
        resolve_continuity(project, shot)
      except (ValueError, TypeError) as exc:
        raise ValueError(f"{label}.production.continuity: {exc}") from exc

    if isinstance(settings, dict) and "dialogue" in settings:
      from ai_studio.core.director.dialogue import normalize_dialogue, require_legacy_dialogue_safe
      try:
        normalize_dialogue(project, shot)
        if video_mode is not None:
          require_legacy_dialogue_safe([shot])
      except (ValueError, TypeError) as exc:
        raise ValueError(f"{label}.production.dialogue: {exc}") from exc

    if "duration" in shot:
      durations.append(_positive_number(shot["duration"], f"{label}.duration"))

    motion = shot.get("h3_motion_prompt")
    if not isinstance(motion, str) or not motion.strip():
      raise ValueError(f"{label}.h3_motion_prompt 必须是非空字符串")

    if str(shot.get("narration") or "").strip():
      narrated += 1

  if "music" in project:
    music = project["music"]
    if not isinstance(music, dict):
      raise ValueError(f"{source}: music 必须是对象")

    music_duration = None
    if "duration" in music:
      music_duration = _positive_number(music["duration"], f"{source}.music.duration")

    for key in ("intro_target", "outro_target"):
      if key in music:
        _positive_number(music[key], f"{source}.music.{key}")

    lyrics = music.get("lyrics") or ""
    lyric_lines = []
    if isinstance(lyrics, str):
      lyric_lines = [
          line.strip() for line in lyrics.splitlines()
          if line.strip() and not line.strip().startswith(("[", "(", "（"))
      ]

    # MV 铁律（docs/SKILL.md:163）：带词镜头一一对应歌词行，镜头时长总和等于
    # music.duration。漫剧 music.lyrics 通常为 "[Instrumental]"，无歌词行时跳过。
    prod = project.get("production")
    timeline = prod.get("timeline") if isinstance(prod, dict) else None
    # Only the distinct, explicitly opted-in director timeline decouples lyric
    # cues from visual shot cuts. The historical legacy CLI remains strict.
    independent_timing = (video_mode is None and isinstance(timeline, dict)
                          and timeline.get("mode") == "music")
    if lyric_lines and not independent_timing:
      if narrated != len(lyric_lines):
        raise ValueError(
            f"{source}: 带词 narration 条数 {narrated} 与歌词行数 {len(lyric_lines)} 不一致"
        )
      if music_duration is not None and len(durations) == len(shots):
        shot_total = sum(durations)
        if abs(shot_total - music_duration) > 0.01:
          raise ValueError(
              f"{source}: shots 时长总和 {shot_total:.2f}s 与 music.duration "
              f"{music_duration:.2f}s 不一致"
          )

  if "h3_ambience_gain_db" in project:
    raw_gain = project["h3_ambience_gain_db"]
    if isinstance(raw_gain, bool):
      raise ValueError(f"{source}: h3_ambience_gain_db 必须是数字（dB），不能是布尔值")
    try:
      gain = float(raw_gain)
    except (TypeError, ValueError) as exc:
      raise ValueError(f"{source}: h3_ambience_gain_db 必须是数字（dB）") from exc
    if not math.isfinite(gain):
      raise ValueError(f"{source}: h3_ambience_gain_db 必须是有限数字（dB）")

  mode = (
      str(camera_template).lower()
      if camera_template is not None
      else str(_load_lint_cfg().get("camera_template") or "error").lower()
  )
  _lint_camera(project, shots, source, mode)
  if str(video_mode or "").lower() == "fl2va":
    if production_kind == "mv" and project.get("mv_frame_mode") == "fl2va":
      for shot in shots:
        end = shot.get("keyframe_end_t2i_prompt")
        if not isinstance(end, str) or not end.strip():
          raise ValueError(f"{source}: shots[{shot['shot_id']}].keyframe_end_t2i_prompt 必须明确描述本镜尾帧")
        if shot.get("lip_sync") is True:
          raise ValueError(f"{source}: MV FL2VA 只渲染画面，不支持 lip_sync=true；请用 Pika 音频参考路线")
    _validate_fl2va_shots(project, shots, source)
  _lint_shots(project, shots, source, voice_durations, video_mode=video_mode, production_kind=production_kind)

  pl_mode = (
      str(prompt_lint).lower()
      if prompt_lint is not None
      else str(_load_lint_cfg().get("prompt_lint") or "error").lower()
  )
  if pl_mode != "off":
    findings = lint_project(
        project,
        voice_presets=voice_presets,
        voice_durations=voice_durations,
        video_mode=video_mode, production_kind=production_kind,
    )
    enforce(findings, mode=pl_mode, source=source)
  return project
