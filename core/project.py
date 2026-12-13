"""Lightweight validation for project.json files; no third-party dependency."""
from __future__ import annotations

import json
import math
import re
from pathlib import Path
from typing import Any

from .h3_prompt import (
    build_r2va_prompt,
    first_frame_clause,
    has_camera_motion,
    infer_onscreen_speaker,
    locked_off_phrases,
    resolve_voice_mode,
)
from .prompt_lint import (
    SPEECH_SECONDS_PER_CHAR,
    _estimate_speech_seconds,
    enforce,
    lint_project,
)

BASE_DIR = Path(__file__).resolve().parent.parent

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
  """Reject locked-off boilerplate and shots without any camera movement."""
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
    elif not has_camera_motion(motion):
      problems.append(
          f"shots[{sid}].h3_motion_prompt 没有任何摄影机运动（需使用 Push In / Pan / "
          "Truck / Tilt / Pedestal / Arc Shot / Tracking Shot 等官方运镜词）"
      )
  if not problems:
    return
  message = f"{source}: 运镜校验未通过 —— " + "；".join(problems)
  if mode == "warn":
    print(f"  [警告] {message}")
    return
  raise ValueError(
      message
      + "。请重写该镜的 h3_motion_prompt（见 docs/SKILL.md「运镜与动作设计铁律」），"
        "或把 config.json 的 lint.camera_template 改为 \"warn\" 临时放行。"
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
  from .media_utils import media_dur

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
                voice_durations: dict[int, float] | None = None) -> None:
  """Soft checks: repeated boilerplate, off-screen speech, dead air."""
  anchor = str(project.get("character_anchor") or "")
  onscreen = str(project.get("onscreen_speaker") or "").strip() or infer_onscreen_speaker(anchor)
  measured = voice_durations or {}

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
    voice_mode, _, subject_visible = resolve_voice_mode(project, shot)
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
          f"pi-H3 1.5 的提示词正文需为英文，请补 emotion_en（英文语气描述）。"
      )

    if narration and "duration" in shot:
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
      if lip_sync and speaker and speaker != onscreen:
        raise ValueError(
            f"{source}: shots[{sid}].lip_sync=true 但 speaker={speaker} 不是画内角色"
            f"（onscreen_speaker={onscreen}），画外音不能驱动口型。"
        )
      if lip_sync and shot.get("no_anchor"):
        raise ValueError(
            f"{source}: shots[{sid}].lip_sync=true 但该镜是 no_anchor（画面里没有画内角色），"
            "无法对口型。"
        )

    if voice_mode == "r2v":
      prompt = build_r2va_prompt(
          motion, project,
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


def validate_project(project: Any, source: str = "project.json",
                    camera_template: str | None = None,
                    voice_durations: dict[int, float] | None = None,
                    prompt_lint: str | None = None,
                    voice_presets: dict[str, str] | None = None) -> dict:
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
    if lyric_lines:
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
  _lint_shots(project, shots, source, voice_durations)

  pl_mode = (
      str(prompt_lint).lower()
      if prompt_lint is not None
      else str(_load_lint_cfg().get("prompt_lint") or "off").lower()
  )
  if pl_mode != "off":
    findings = lint_project(
        project,
        voice_presets=voice_presets,
        voice_durations=voice_durations,
    )
    enforce(findings, mode=pl_mode, source=source)
  return project
