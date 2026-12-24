"""GPU 前的提示词与参数拦截器（official-standard gate）。

规则全部来自 2026-12-13 对四个模型官方口径的逐条核对，每条都带官方依据原文，
见 RULES 表与 docs/SKILL.md「进 GPU 前拦截」。设计原则：

- 只读、纯字符串/数值判断，不碰 ComfyUI、不占 GPU，可在写盘后立即执行；
- error 表示官方文档直接判定为错误写法或越界参数（会真实造成重跑）；
- warn 表示官方建议偏离或需要人判断的厚度问题，默认不阻断渲染；
- 放行口子只有一个：config.json 的 ``lint.prompt_lint`` 设为 ``"warn"`` 或 ``"off"``。
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .h3_grid import snap_h3_frames, snap_h3_frames_nearest
from .h3_prompt import (
    DEFAULT_MUSIC,
    DEFAULT_SOUNDSCAPE,
    build_fl2va_prompt,
    build_i2va_prompt,
    build_pika_ref2va_prompt,
    build_r2va_prompt,
    first_frame_clause,
    has_song_vocals, pika_preflight_audio, pika_planned_relations,
    normalize_camera_terms,
    resolve_shot_cast,
    resolve_voice_mode,
    tailframe_prompt,
    _timeline_body,
)

BASE_DIR = Path(__file__).resolve().parent.parent

ERROR = "error"
WARN = "warn"

# --- 官方数值边界 -----------------------------------------------------------
H3_MIN_SEC = 4.0                     # MiniMax H3：output duration 4-15 s
H3_MAX_SEC = 15.0
H3_FPS = 24                          # H3 输出 24 FPS
ACE_CAPTION_MAX_CHARS = 512          # ACE-Step INFERENCE.md: caption max 512 characters
T2I_MIN_WORDS = 200                  # Qwen-Image-2.1 t2i 模板：约 20 句 / 400-500 词
H3_I2V_MIN_WORDS = 150               # base-en.txt 逐镜详述要求（拼接后正文）
H3_REF2VA_MIN_WORDS = 350            # ref-en.txt：detailed_description 通常 350-500 词
H3_REF2VA_MAX_WORDS = 500

SPEECH_SECONDS_PER_CHAR = 0.33       # 实测中文中性语速（秒/字）
SLOW_SPEECH_SECONDS_PER_CHAR = 0.50  # 实测中文「语速很慢」instruct（秒/字）
SPEECH_SECONDS_PER_EN_WORD = 0.42    # 实测英文单词中性语速（秒/词）
SLOW_SPEECH_SECONDS_PER_EN_WORD = 0.62
LINE_TAIL_TOLERANCE_SEC = 0.5

REF2VA_MAX_IMAGES = 9
REF2VA_MAX_VIDEOS = 3
REF2VA_MAX_AUDIOS = 3
REF2VA_MAX_FILES = 12

# Qwen3-TTS README 的 speaker 母语表（官方原文，不得凭记忆改写）
SPEAKER_NATIVE_LANGUAGE = {
    "Vivian": "Chinese",
    "Serena": "Chinese",
    "Uncle_Fu": "Chinese",
    "Dylan": "Chinese (Beijing Dialect)",
    "Eric": "Chinese (Sichuan Dialect)",
    "Ryan": "English",
    "Aiden": "English",
    "Ono_Anna": "Japanese",
    "Sohee": "Korean",
}

SPEAKER_ALIAS_KEYWORDS = (
    ("萝莉", ("萝莉", "小女孩", "少女", "萌妹", "妹妹")),
    ("女主", ("女", "姐", "娘", "公主", "皇后", "太太")),
    ("反派", ("反派", "魔", "恶", "BOSS", "boss")),
    ("老者", ("老", "爷", "师父", "长老", "系统")),
    ("男主", ("男主", "少爷", "殿下", "将军", "战神")),
)

# --- 预编译正则模式 ---------------------------------------------------------
RANGE_BRACKET_RE = re.compile(r"\[\s*\d+(?:\.\d+)?\s*s\s*[-–~]\s*\d+(?:\.\d+)?\s*s\s*\]", re.I)
RANGE_WORD_RE = re.compile(
    r"\bfrom\s+(?:\d{2}:\d{2}(?:\.\d+)?|\d+(?:\.\d+)?\s*s(?:econds)?)\s+to\s+"
    r"(?:\d{2}:\d{2}(?:\.\d+)?|\d+(?:\.\d+)?\s*s(?:econds)?)",
    re.I,
)
NEGATIVE_RE = re.compile(
    r"\b(?:no|without|avoid|free\s+of|must\s+not|never|don't|do\s+not)\s+(?:any\s+)?"
    r"(?:text|letters|words|watermark|subtitle|caption|logo|dialogue|narration|speech|voice|voices|"
    r"singing|vocals|music|band|people|crowd|camera\s?move\w*|zoom|pan|tilt|cut|fade|"
    r"deformed|extra\s+limbs|bad\s+hands|blurry|artifacts|distortion|noise|"
    r"sheer\s+fabric|see[-\s]?through(?:\s+\w+)?|bare\s+skin|exposed\s+skin|holes)\b",
    re.I,
)
RATIO_RE = re.compile(
    r"\b\d{1,2}\s*:\s*\d{1,2}\b|\b\d{3,4}\s*[x×]\s*\d{3,4}\b|"
    r"\b(?:4|8|16|32)\s?k\b|\b1080p?\b|\b720p\b",
    re.I,
)
_TIMESTAMP_RE = re.compile(r"(?:\bAt\s+)?\b\d{1,2}:\d{2}(?::\d{2})?\.\d+\b")
CAMERA_MOVE_RE = re.compile(
    r"\bcamera\s+(?:slowly\s+|quickly\s+)?"
    r"(?:pans?|tilts?|trucks?|pedestals?|pushes?|pulls?|dollies?|tracks?|cranes?|zooms?|orbits?)\b",
    re.I,
)
BOOSTER_RE = re.compile(
    r"\b(?:unreal\s+engine(?:\s*\d+)?|octane\s+render|vray|corona\s+render|trending\s+on\s+artstation"
    r"|masterpiece|best\s+quality|ultra[-\s]?detailed|highly[-\s]?detailed|high\s+resolution"
    r"|photorealistic\s+3d\s+render|studio\s+lighting\s+setup)\b",
    re.I,
)
H3_ABSTRACT_ADJECTIVE_RE = re.compile(
    r"\b(?:cinematic|photorealistic|hyperrealistic|stunning|beautiful|gorgeous|breathtaking|masterpiece)\b",
    re.I,
)
NUMERIC_AGE_RE = re.compile(r"\b(?:\d{1,3}[-\s]?(?:year|yr|yo)s?[-\s]?old|aged\s+\d{1,3})\b", re.I)
ELLIPSIS_RE = re.compile(r"…|\.\.\.")
SLOW_RATE_RE = re.compile(r"很慢|极慢|格外慢|缓慢|语速慢|slow(?:ly)?\b|very\s+slow", re.I)
INSTRUMENTAL_BAN_TAG_RE = re.compile(
    r"\b(?:no\s+vocals?|without\s+vocals?|non[-\s]?vocal|instrumental)\b", re.I
)
CJK_RE = re.compile(r"[\u4e00-\u9fff]")
EN_WORD_RE = re.compile(r"[A-Za-z][A-Za-z'-]*")
SPLIT_TERMS_RE = re.compile(r"[,;\n，；]")

RULES: dict[str, tuple[str, str]] = {
    "h3_range_notation": (ERROR, "MiniMax H3：用单一时间点 At 00:05.000，禁止 [5s-8s] 区间写法"),
    "h3_shot_label_written_in": (WARN, "MiniMax H3：At 时间戳只标真切镜点，[Shot 1] 由脚本自动补齐"),
    "h3_negative_directive": (ERROR, "MiniMax H3：cfg 1 无负面分支，禁列清单反而引入概念"),
    "h3_canvas_ratio_written_in": (ERROR, "MiniMax H3：画幅交给 width/height，提示词不写比例"),
    "h3_abstract_adjectives": (WARN, "MiniMax H3：少用 cinematic / beautiful 等抽象画质词，改写具体物理动作"),
    "h3_canvas_not_multiple_of_32": (ERROR, "MiniMax H3：输出尺寸必须是 32 的倍数"),
    "h3_canvas_changed": (ERROR, "MiniMax H3：改画布会改视频 latent，同 seed 台词与服从度都变，重渲不可比"),
    "h3_duration_out_of_range": (ERROR, "MiniMax H3：官方输出时长 4-15 秒"),
    "fl2va_first_frame_prompt_missing": (ERROR, "FL2VA：每镜需要首帧画面描述"),
    "fl2va_endpoint_prompt_missing": (ERROR, "FL2VA：每镜需要尾帧提示词或可推导的动作终点"),
    "fl2va_transition_missing": (ERROR, "FL2VA：提示词必须描述首帧到尾帧的过渡"),
    "h3_ref_limit_exceeded": (ERROR, "MiniMax H3 Ref2VA：≤9 图 / ≤3 视频 / ≤3 音频 / 总文件 ≤12"),
    "h3_scheduler_off_official": (WARN, "pi-H3 1.5：2 步与 4 步都用 max_raw_t 1.0、final_step_size_scale 0.5"),
    "h3_lip_sync_cast_conflict": (ERROR, "画内口型必须由当前镜头 cast 中可见的角色驱动"),
    "h3_frame_snap": (WARN, "H3 帧数吸附 17k+5 后与请求镜长差 >1 帧，音画对轴会漂"),
    "h3_thin_prompt": (WARN, "MiniMax H3：按模式补足具体视觉/动作细节；Ref2VA 的 detailed_description 通常为 350-500 英文词"),
    "h3_overlong_prompt": (WARN, "MiniMax H3 Ref2VA 的 detailed_description 通常为 350-500 英文词；删掉重复模板和无关动作"),
    "h3_motion_overloaded": (WARN, "MiniMax H3：一镜用一个主动作和有动机的运镜，避免多段动作与多次换向抢节奏"),
    "h3_ref2va_structure": (ERROR, "MiniMax H3 Ref2VA：必须按官方六段字段名与顺序组织完整提示词"),
    "t2i_ratio_or_resolution": (ERROR, "Qwen-Image 2.1：描述中不写宽高比与分辨率（含 style_suffix 拼接后）"),
    "t2i_quality_booster": (ERROR, "Qwen-Image 2.1：不写画质堆叠词与渲染器名（含 style_suffix 拼接后）"),
    "t2i_numeric_age": (ERROR, "Qwen-Image 2.1：年龄写人生阶段，不写数字"),
    "t2i_style_negative_conflict": (ERROR, "style_suffix 与 negative_prompt 互相否定，实机 A/B 已验证只改一边无效"),
    "t2i_thin_prompt": (WARN, "Qwen-Image 2.1 模板约 20 句 / 400-500 词，过薄会丢构图服从"),
    "t2i_steps_low": (WARN, "Qwen-Image 2.1：发布管线 40-50 步，手指类细节约 30 步才收敛"),
    "t2i_negative_ignored": (WARN, "ComfyUI Qwen-Image：cfg 1 时跳过 negative 分支，负面词完全不生效"),
    "tts_speaker_language_mismatch": (ERROR, "Qwen3-TTS：建议用每个 speaker 的母语取最佳效果"),
    "tts_rate_conflicts_with_duration": (ERROR, "Qwen3-TTS：instruct 写慢语速时实测秒/字约 0.5，短镜装不下"),
    "tts_line_overruns_shot": (ERROR, "台词按语速估算已超出镜长，成片必然剪切或留空档"),
    "tts_ellipsis_in_line": (WARN, "MiniMax H3：省略号常伤清晰度"),
    "ace_caption_too_long": (ERROR, "ACE-Step 1.5：caption 上限 512 字符"),
    "ace_instrumental_negative_tags": (WARN, "ACE-Step：器乐开关是 lyrics=[Instrumental]，官方要求 tags 避免互斥描述"),
    "ace_language_set_for_instrumental": (WARN, "ACE-Step 1.5：纯器乐轨 language 应留 unknown"),
    "ace_seed_randomized": (WARN, "ACE-Step 官方 For Consistency：固定 seed、use_random_seed=False"),
    "workflow_format_unsupported": (WARN, "工作流 JSON 非 ComfyUI API 格式（缺少 inputs），节点级规则未生效"),
}


@dataclass(frozen=True)
class Finding:
    rule: str
    target: str
    message: str
    level: str

    def __str__(self) -> str:
        basis = RULES.get(self.rule, ("", ""))[1]
        return f"[{self.level.upper()}] {self.rule} @ {self.target}：{self.message}（依据：{basis}）"


def rules_covered() -> tuple[str, ...]:
    return tuple(RULES)


def speaker_native_language(preset: str) -> str:
    return SPEAKER_NATIVE_LANGUAGE.get(str(preset or "").strip(), "")


def normalize_speaker_label(speaker: str) -> str:
    """把自由写的说话标签收敛到内置六类（与配音分轨共用一套规则）。"""
    s = (speaker or "旁白").strip()
    for key, keywords in SPEAKER_ALIAS_KEYWORDS:
        if s == key or any(k in s for k in keywords):
            return key
    return "旁白"


def _words(text: str) -> int:
    return len(EN_WORD_RE.findall(text or ""))


def song_timed_lines(project: dict) -> set[str]:
    """Only sung cues use the song timeline instead of estimated speech rates."""
    music = project.get("music")
    if project.get("tts_enabled") is not False or not isinstance(music, dict) or not has_song_vocals(project):
        return set()
    return {
        line.strip() for line in str(music["lyrics"]).splitlines()
        if line.strip() and not line.strip().startswith(("[", "(", "（"))
    }


def _estimate_speech_seconds(text: str, *, slow: bool = False) -> tuple[float, str]:
    """同时支持纯中文、纯英文及中英混排的台词时长估算。"""
    cjk_count = len(CJK_RE.findall(text))
    en_count = len(EN_WORD_RE.findall(text))
    cjk_rate = SLOW_SPEECH_SECONDS_PER_CHAR if slow else SPEECH_SECONDS_PER_CHAR
    en_rate = SLOW_SPEECH_SECONDS_PER_EN_WORD if slow else SPEECH_SECONDS_PER_EN_WORD

    if cjk_count > 0 or en_count > 0:
        est = cjk_count * cjk_rate + en_count * en_rate
        parts = []
        if cjk_count:
            parts.append(f"{cjk_count} 汉字")
        if en_count:
            parts.append(f"{en_count} 英文词")
        return est, " + ".join(parts)

    raw_len = len(re.sub(r"\s+", "", text))
    return raw_len * cjk_rate, f"{raw_len} 字符"


def _add(findings: list[Finding], rule: str, target: str, message: str) -> None:
    findings.append(Finding(rule=rule, level=RULES[rule][0], target=target, message=message))


def _match_terms(value: str) -> list[str]:
    return [t.strip().lower() for t in SPLIT_TERMS_RE.split(value or "") if t.strip()]


def _has_ratio_token(text: str, *, strip_timestamps: bool = False) -> bool:
    probe = _TIMESTAMP_RE.sub(" ", text) if strip_timestamps else text
    return bool(RATIO_RE.search(probe))


def _negative_conflicts(style: str, negative: str) -> list[str]:
    hay = re.sub(r"\s+", " ", (style or "").lower())
    hits = []
    for term in _match_terms(negative):
        probe = re.sub(r"\s+", " ", term)
        if len(probe) >= 4 and re.search(rf"\b{re.escape(probe)}\b", hay):
            hits.append(term)
    return hits


def _h3_body_words(assembled_prompt: str) -> int:
    """统计组装后进入 H3 的核心描述正文英文词数（与 project.py 保持同一口径）。"""
    if "detailed_description:" in assembled_prompt:
        body = assembled_prompt.split("detailed_description:", 1)[-1]
    elif "integrated_multimodal_description:" in assembled_prompt:
        body = assembled_prompt.split("integrated_multimodal_description:", 1)[-1]
    else:
        body = assembled_prompt
    body = body.split("overall_soundscape:", 1)[0]
    return _words(body)


def lint_project(
    project: dict,
    *,
    voice_presets: dict[str, str] | None = None,
    language: str = "Chinese",
    fps: int = H3_FPS,
    bgm_seed_source: Any = ...,
    voice_durations: dict[int, float] | None = None,
    video_mode: str | None = None,
    production_kind: str | None = None,
) -> list[Finding]:
    """按 project.json 校验拼装前与拼装后的首帧 / H3 / TTS / ACE-Step 四类提示词与参数。"""
    findings: list[Finding] = []
    shots = [s for s in (project.get("shots") or []) if isinstance(s, dict)]
    style = str(project.get("style_suffix") or "")
    negative = str(project.get("negative_prompt") or "")
    anchor = str(project.get("character_anchor") or "")
    soundscape = str(project.get("h3_soundscape") or DEFAULT_SOUNDSCAPE)
    music_desc = str(project.get("h3_music") or DEFAULT_MUSIC)
    plans = pika_planned_relations(project, production_kind, fps) if video_mode == "pika_ref2va" else {}
    measured = voice_durations or {}
    sung_lines = song_timed_lines(project)

    # 1. 全局拼接字段校验（style_suffix / character_anchor / h3_soundscape）
    conflicts = _negative_conflicts(style, negative)
    if conflicts:
        _add(
            findings,
            "t2i_style_negative_conflict",
            "style_suffix/negative_prompt",
            f"style_suffix 与 negative_prompt 同时出现 {conflicts}，两边互相否定",
        )
    if RATIO_RE.search(style):
        _add(
            findings,
            "t2i_ratio_or_resolution",
            "style_suffix",
            f"全局后缀命中 {RATIO_RE.findall(style)[:3]}，拼入任意首帧均违规",
        )
    style_boost = BOOSTER_RE.findall(style)
    if style_boost:
        _add(
            findings,
            "t2i_quality_booster",
            "style_suffix",
            f"全局后缀命中画质堆叠词 {sorted(set(b.lower() for b in style_boost))}",
        )
    if anchor and (not shots or any("cast" not in shot for shot in shots)):
        neg_anchor = NEGATIVE_RE.findall(anchor)
        if neg_anchor:
            _add(
                findings,
                "h3_negative_directive",
                "character_anchor",
                f"角色锚点含否定词 {sorted(set(n.strip() for n in neg_anchor if n.strip()))}，拼入 H3 会反向引入",
            )
        age_anchor = NUMERIC_AGE_RE.findall(anchor)
        if age_anchor:
            _add(
                findings,
                "t2i_numeric_age",
                "character_anchor",
                f"角色锚点出现数字年龄 {age_anchor}，官方要求写人生阶段",
            )
    if soundscape:
        neg_sound = NEGATIVE_RE.findall(soundscape)
        if neg_sound:
            _add(
                findings,
                "h3_negative_directive",
                "h3_soundscape",
                f"全局音景含否定词 {sorted(set(n.strip() for n in neg_sound if n.strip()))}，H3 无负面分支会反向引入",
            )

    # 2. 逐镜校验
    for shot in shots:
        sid = shot.get("shot_id")
        motion = str(shot.get("h3_motion_prompt") or "")
        keyframe = str(shot.get("keyframe_t2i_prompt") or "")
        endframe = str(shot.get("keyframe_end_t2i_prompt") or "")
        narration = str(shot.get("narration") or "").strip()
        emotion = str(shot.get("emotion") or "") or str(shot.get("instruct") or "")
        speaker = str(shot.get("speaker") or "").strip()
        casting = resolve_shot_cast(project, shot)
        shot_project = casting.prompt_project(project)
        shot_motion = casting.motion_prompt(motion)

        motion_beats = len(re.findall(r"\bthen\b", motion, re.I)) + 1
        camera_moves = len(CAMERA_MOVE_RE.findall(motion))
        if motion_beats >= 3 or camera_moves >= 2:
            _add(
                findings,
                "h3_motion_overloaded",
                f"shots[{sid}].h3_motion_prompt",
                f"检测到约 {motion_beats} 个动作节拍和 {camera_moves} 次运镜；建议检查是否有互不相关的动作，"
                "并把多次换向收敛成一条有明确构图目的的路径。",
            )

        if RANGE_BRACKET_RE.search(motion) or RANGE_WORD_RE.search(motion):
            _add(
                findings,
                "h3_range_notation",
                f"shots[{sid}].h3_motion_prompt",
                "出现区间式时间标注：官方只在真切镜处用 At 00:0X.000，一镜到底要改成 then 顺承的连续散文",
            )
        if "[Shot" in motion or _TIMESTAMP_RE.search(motion):
            _add(
                findings,
                "h3_shot_label_written_in",
                f"shots[{sid}].h3_motion_prompt",
                "手写了 [Shot N] 或 At 00:0X.000：脚本会自动补 [Shot 1]，单条素材里的切镜时间戳属误用",
            )
        neg = NEGATIVE_RE.findall(motion)
        if neg:
            _add(
                findings,
                "h3_negative_directive",
                f"shots[{sid}].h3_motion_prompt",
                f"写了否定/禁列短语 {sorted(set(n.strip() for n in neg if n.strip()))}，H3 无负面分支会反向引入",
            )
        if _has_ratio_token(motion, strip_timestamps=True):
            _add(
                findings,
                "h3_canvas_ratio_written_in",
                f"shots[{sid}].h3_motion_prompt",
                "H3 提示词里写了画幅比例/分辨率",
            )
        abstract_hits = H3_ABSTRACT_ADJECTIVE_RE.findall(motion)
        if abstract_hits:
            _add(
                findings,
                "h3_abstract_adjectives",
                f"shots[{sid}].h3_motion_prompt",
                f"命中抽象画质词 {sorted(set(a.lower() for a in abstract_hits))}，易削弱物理动作表现",
            )
        if ELLIPSIS_RE.search(narration):
            _add(findings, "tts_ellipsis_in_line", f"shots[{sid}].narration", "台词含省略号")

        if RATIO_RE.search(keyframe):
            _add(
                findings,
                "t2i_ratio_or_resolution",
                f"shots[{sid}].keyframe_t2i_prompt",
                f"命中 {RATIO_RE.findall(keyframe)[:3]}，比例交给 latent 尺寸",
            )
        boost = BOOSTER_RE.findall(keyframe)
        if boost:
            _add(
                findings,
                "t2i_quality_booster",
                f"shots[{sid}].keyframe_t2i_prompt",
                f"命中画质堆叠词 {sorted(set(b.lower() for b in boost))}",
            )
        age = NUMERIC_AGE_RE.findall(keyframe)
        if age:
            _add(
                findings,
                "t2i_numeric_age",
                f"shots[{sid}].keyframe_t2i_prompt",
                f"出现数字年龄 {age}，官方要求写人生阶段",
            )
        if str(video_mode or "").lower() == "fl2va" and endframe:
            if RATIO_RE.search(endframe):
                _add(
                    findings,
                    "t2i_ratio_or_resolution",
                    f"shots[{sid}].keyframe_end_t2i_prompt",
                    f"命中 {RATIO_RE.findall(endframe)[:3]}，比例交给 latent 尺寸",
                )
            end_boost = BOOSTER_RE.findall(endframe)
            if end_boost:
                _add(
                    findings,
                    "t2i_quality_booster",
                    f"shots[{sid}].keyframe_end_t2i_prompt",
                    f"命中画质堆叠词 {sorted(set(b.lower() for b in end_boost))}",
                )
            end_age = NUMERIC_AGE_RE.findall(endframe)
            if end_age:
                _add(
                    findings,
                    "t2i_numeric_age",
                    f"shots[{sid}].keyframe_end_t2i_prompt",
                    f"出现数字年龄 {end_age}，官方要求写人生阶段",
                )

        # 评估拼接 style + anchor 后的 T2I 完整厚度
        t2i_parts = [keyframe]
        if casting.members is not None:
            t2i_parts.append(casting.frame_clause())
            for description in casting.members:
                if NUMERIC_AGE_RE.search(description):
                    _add(findings, "t2i_numeric_age", f"shots[{sid}].cast",
                         "角色资产描述中出现数字年龄，改用人生阶段")
                if NEGATIVE_RE.search(description):
                    _add(findings, "h3_negative_directive", f"shots[{sid}].cast",
                         "角色资产描述包含否定词，拼入 H3 会反向引入")
        elif anchor and casting.visible:
            t2i_parts.append(anchor)
        if style:
            t2i_parts.append(style)
        full_t2i_words = _words(", ".join(p for p in t2i_parts if p))
        if _words(keyframe) and full_t2i_words < T2I_MIN_WORDS:
            _add(
                findings,
                "t2i_thin_prompt",
                f"shots[{sid}].keyframe_t2i_prompt",
                f"拼接后仅 {full_t2i_words} 词（单镜 {_words(keyframe)} 词），官方模板约 400-500 词",
            )

        # 模拟实际送入 H3 的完整提示词并检查厚度
        voice_mode, onscreen_spk, subject_visible = resolve_voice_mode(project, shot, cast=casting)
        if casting.members is not None and shot.get("lip_sync") is True and (
            not narration or voice_mode != "r2v"
        ):
            _add(findings, "h3_lip_sync_cast_conflict", f"shots[{sid}].lip_sync",
                 "lip_sync=true 要求当前镜头有台词且说话人属于画内 cast")
        fl2va = str(video_mode or "").lower() == "fl2va"
        pika_ref2va = str(video_mode or "").lower() == "pika_ref2va"
        pika_audio = pika_preflight_audio(project, shot, voice_mode, production_kind, plans) if pika_ref2va else {}
        is_pika_audio_ref = bool(pika_audio.get("audio_reference"))
        is_r2v = (
            voice_mode == "r2v" and not fl2va and not pika_ref2va
            and str(video_mode or "").lower() != "i2va"
        )
        comp = first_frame_clause(keyframe)
        if fl2va:
            clip_duration = float(shot.get("duration") or H3_MIN_SEC)
            prompt_frames = snap_h3_frames(round(clip_duration * fps))
            assembled_h3 = build_fl2va_prompt(
                shot_motion,
                prompt_frames / fps,
                soundscape,
                music_desc,
                style=style,
                subject=casting.subject if subject_visible else "",
                narration=narration,
                speaker=speaker,
                emotion=str(shot.get("emotion_en") or emotion),
                native_dialogue=voice_mode == "r2v" and subject_visible,
            )
            if not keyframe.strip():
                _add(
                    findings,
                    "fl2va_first_frame_prompt_missing",
                    f"shots[{sid}].keyframe_t2i_prompt",
                    "缺少首帧画面描述",
                )
            if not tailframe_prompt(shot, project).strip():
                _add(
                    findings,
                    "fl2va_endpoint_prompt_missing",
                    f"shots[{sid}].keyframe_end_t2i_prompt",
                    "既没有尾帧提示词，也无法从动作提示词推导终点",
                )
            transition = _timeline_body(normalize_camera_terms(motion))
            if (
                not transition.strip()
                or "Picture 1" not in assembled_h3
                or "Picture 2" not in assembled_h3
                or transition not in assembled_h3
            ):
                _add(
                    findings,
                    "fl2va_transition_missing",
                    f"shots[{sid}].h3_motion_prompt",
                    "缺少从首帧到尾帧的连续动作 / 运镜描述",
                )
        elif pika_ref2va:
            assembled_h3 = build_pika_ref2va_prompt(
                shot_motion,
                shot_project,
                soundscape,
                music_desc,
                narration=narration,
                emotion=str(shot.get("emotion_en") or emotion),
                speaker=speaker,
                onscreen_speaker=onscreen_spk,
                subject_visible=subject_visible,
                composition=comp,
                duration=float(shot.get("duration") or H3_MIN_SEC),
                **pika_audio,
            )
            ref2va_sections = re.findall(
                r"(?m)^(subject_definitions|summary|retention_analysis|detailed_description|"
                r"overall_soundscape|non_diegetic_music):",
                assembled_h3,
            )
            required_ref2va_sections = [
                "subject_definitions", "summary", "retention_analysis",
                "detailed_description", "overall_soundscape", "non_diegetic_music",
            ]
            if ref2va_sections != required_ref2va_sections:
                _add(
                    findings,
                    "h3_ref2va_structure",
                    f"shots[{sid}].h3_motion_prompt",
                    f"Ref2VA 六段字段缺失、重复或顺序错误：{ref2va_sections}",
                )
        elif is_r2v:
            assembled_h3 = build_r2va_prompt(
                shot_motion,
                shot_project,
                soundscape,
                music_desc,
                narration=narration,
                emotion=str(shot.get("emotion_en") or emotion),
                speaker=speaker,
                onscreen_speaker=onscreen_spk,
                subject_visible=subject_visible,
                composition=comp,
            )
        else:
            assembled_h3 = build_i2va_prompt(
                shot_motion,
                soundscape,
                music_desc,
                style=style,
                subject=casting.subject if subject_visible else "",
                composition=comp,
            )
        floor = H3_REF2VA_MIN_WORDS if is_r2v or pika_ref2va else H3_I2V_MIN_WORDS
        h3_words = _h3_body_words(assembled_h3)
        if not fl2va and _words(motion) and h3_words < floor:
            _add(
                findings,
                "h3_thin_prompt",
                f"shots[{sid}].h3_motion_prompt",
                f"拼装后正文仅 {h3_words} 词，"
                f"{'Pika Ref2VA' if pika_ref2va else 'r2v' if is_r2v else 'i2v'} 镜建议 ≥{floor} 词",
            )
        elif not fl2va and (is_r2v or pika_ref2va) and h3_words > H3_REF2VA_MAX_WORDS:
            _add(
                findings,
                "h3_overlong_prompt",
                f"shots[{sid}].h3_motion_prompt",
                f"Ref2VA detailed_description 有 {h3_words} 词，超过通常建议的 {H3_REF2VA_MAX_WORDS} 词；"
                "删掉重复身份说明、模板微动作和无关环境变化。",
            )

        if "duration" in shot and shot["duration"] is not None:
            dur = float(shot["duration"])
            if dur < H3_MIN_SEC or dur > H3_MAX_SEC:
                _add(
                    findings,
                    "h3_duration_out_of_range",
                    f"shots[{sid}].duration",
                    f"{dur:.2f}s 超出官方 {H3_MIN_SEC:.0f}-{H3_MAX_SEC:.0f}s",
                )
            requested = int(round(dur * fps))
            if is_r2v or fl2va or is_pika_audio_ref:
                snapped = snap_h3_frames(requested)  # 画内原生对白与 FL2VA 使用向上吸附
            else:
                snapped = snap_h3_frames_nearest(requested)
            if (is_r2v or fl2va or is_pika_audio_ref) and snapped < requested:
                _add(
                    findings,
                    "h3_frame_snap",
                    f"shots[{sid}].duration",
                    f"请求 {requested} 帧吸附到 {snapped} 帧，差 {requested - snapped} 帧（画内对白 / FL2VA 不可向下吸附）",
                )
            if narration and (narration not in sung_lines or (isinstance(sid, int) and measured.get(sid))):
                is_slow = bool(SLOW_RATE_RE.search(emotion))
                est_sec, desc = _estimate_speech_seconds(narration, slow=is_slow)
                actual_dur = measured.get(sid) if isinstance(sid, int) else None
                effective_speech = actual_dur if actual_dur else est_sec

                if is_slow and dur < effective_speech:
                    _add(
                        findings,
                        "tts_rate_conflicts_with_duration",
                        f"shots[{sid}].emotion",
                        f"instruct 含慢语速，{desc}需约 {effective_speech:.1f}s，镜长只有 {dur:.1f}s",
                    )
                elif dur < effective_speech + LINE_TAIL_TOLERANCE_SEC:
                    basis_tag = "实测配音" if actual_dur else f"{desc}估算"
                    _add(
                        findings,
                        "tts_line_overruns_shot",
                        f"shots[{sid}].duration",
                        f"台词（{basis_tag} {effective_speech:.1f}s）装不进 {dur:.1f}s 镜长",
                    )
            if narration:
                presets = voice_presets or {}
                preset = str(
                    presets.get(speaker)
                    or presets.get(normalize_speaker_label(speaker))
                    or ""
                ).strip()
                native = speaker_native_language(preset)
                if native and language and not native.lower().startswith(language.strip().lower()):
                    _add(
                        findings,
                        "tts_speaker_language_mismatch",
                        f"shots[{sid}].speaker",
                        f"{preset} 母语是 {native}，台词语言是 {language}",
                    )

    # 3. 音乐配置校验
    music = project.get("music") or {}
    if isinstance(music, dict):
        tags = str(music.get("tags") or "")
        tags_extra = str(music.get("tags_extra") or "")
        combined_tags = f"{tags}, {tags_extra}".strip(", ") if tags_extra else tags
        lyrics = str(music.get("lyrics") or "")
        if len(combined_tags) > ACE_CAPTION_MAX_CHARS:
            _add(
                findings,
                "ace_caption_too_long",
                "music.tags",
                f"拼接 tags_extra 后共 {len(combined_tags)} 字符，超过上限 {ACE_CAPTION_MAX_CHARS}",
            )
        instrumental = lyrics.strip().lower() == "[instrumental]"
        if instrumental and INSTRUMENTAL_BAN_TAG_RE.search(combined_tags):
            _add(
                findings,
                "ace_instrumental_negative_tags",
                "music.tags",
                "器乐轨已由 lyrics=[Instrumental] 决定，tags/tags_extra 再堆 no vocals/instrumental 属互斥描述",
            )
        declared_seed = music.get("seed") if bgm_seed_source is ... else bgm_seed_source
        if instrumental and not isinstance(declared_seed, int):
            _add(findings, "ace_seed_randomized", "music", "未固定 BGM seed（music.seed），重跑会换曲")
    return findings


NODE_KINDS = ("t2i", "h3", "tts", "acestep")


def lint_workflow(
    workflow: dict,
    kind: str,
    *,
    negative_prompt: str = "",
    prev_canvas: tuple[int, int] | None = None,
    bgm_seed: Any = ...,
) -> list[Finding]:
    """按工作流节点参数校验采样步数、cfg、画布、调度与 seed。"""
    findings: list[Finding] = []
    if not isinstance(workflow, dict):
        return findings

    if "nodes" in workflow and isinstance(workflow["nodes"], list):
        _add(
            findings,
            "workflow_format_unsupported",
            f"workflow({kind})",
            "检测到网页 UI 格式工作流，请导出为 API 格式（Save API Format）以启用节点拦截",
        )
        return findings

    nodes = [n.get("inputs") or {} for n in workflow.values() if isinstance(n, dict)]

    if kind == "t2i":
        for node in nodes:
            if "steps" in node and "cfg" in node:
                steps = float(node["steps"])
                cfg = float(node["cfg"])
                if steps < 30:
                    _add(findings, "t2i_steps_low", "KSampler", f"steps={steps:g} 低于官方 40-50 步区间")
                if cfg <= 1.0 and (negative_prompt or "").strip():
                    _add(
                        findings,
                        "t2i_negative_ignored",
                        "KSampler",
                        f"cfg={cfg:g} 时 ComfyUI 跳过 negative 分支，负面词不生效",
                    )

    if kind == "h3":
        for node in nodes:
            width = node.get("width")
            height = node.get("height")
            if width and height:
                if int(width) % 32 or int(height) % 32:
                    _add(
                        findings,
                        "h3_canvas_not_multiple_of_32",
                        "MiniMaxH3Director",
                        f"{width}×{height} 不是 32 的倍数",
                    )
                if prev_canvas and (int(width), int(height)) != tuple(prev_canvas):
                    _add(
                        findings,
                        "h3_canvas_changed",
                        "MiniMaxH3Director",
                        f"画布由 {prev_canvas[0]}×{prev_canvas[1]} 改为 {width}×{height}，同 seed 台词与服从度不可比",
                    )
            for field in ("global_prompt", "prompt"):
                text = str(node.get(field) or "")
                if not text:
                    continue
                neg = NEGATIVE_RE.findall(text)
                if neg:
                    _add(
                        findings,
                        "h3_negative_directive",
                        f"MiniMaxH3Director.{field}",
                        f"写了否定/禁列短语 {sorted(set(n.strip() for n in neg if n.strip()))}",
                    )
                if _has_ratio_token(text, strip_timestamps=True):
                    _add(
                        findings,
                        "h3_canvas_ratio_written_in",
                        f"MiniMaxH3Director.{field}",
                        "global_prompt 写了画幅比例",
                    )
            total_refs = 0
            has_ref = False
            for field in ("images", "videos", "audios"):
                limit = {"images": REF2VA_MAX_IMAGES, "videos": REF2VA_MAX_VIDEOS, "audios": REF2VA_MAX_AUDIOS}[field]
                value = node.get(field)
                if isinstance(value, (list, tuple)):
                    has_ref = True
                    total_refs += len(value)
                    if len(value) > limit:
                        _add(
                            findings,
                            "h3_ref_limit_exceeded",
                            f"MiniMaxH3Director.{field}",
                            f"{field} 传了 {len(value)} 项，上限 {limit}",
                        )
            if has_ref and total_refs > REF2VA_MAX_FILES:
                _add(
                    findings,
                    "h3_ref_limit_exceeded",
                    "MiniMaxH3Director.refs",
                    f"参考文件总数 {total_refs} 项，超出总上限 {REF2VA_MAX_FILES}",
                )
        for node in nodes:
            if "max_raw_t" in node:
                if float(node.get("max_raw_t", 1.0)) != 1.0 or float(node.get("final_step_size_scale", 0.5)) != 0.5:
                    _add(
                        findings,
                        "h3_scheduler_off_official",
                        "pi-Flow Scheduler",
                        f"max_raw_t={node.get('max_raw_t')}、final_step_size_scale={node.get('final_step_size_scale')}，"
                        "pi-H3 1.5 官方两项都用 1.0 / 0.5",
                    )

    if kind == "acestep":
        for node in nodes:
            if "language" not in node and "lyrics" not in node:
                continue
            lyrics = str(node.get("lyrics") or "")
            instrumental = lyrics.strip().lower() == "[instrumental]"
            if instrumental and str(node.get("language") or "").strip() not in ("", "unknown"):
                _add(
                    findings,
                    "ace_language_set_for_instrumental",
                    "TextEncodeAceStepAudio1.5",
                    f"纯器乐轨 language={node.get('language')}，官方语义应留 unknown",
                )
            if len(str(node.get("tags") or "")) > ACE_CAPTION_MAX_CHARS:
                _add(
                    findings,
                    "ace_caption_too_long",
                    "TextEncodeAceStepAudio1.5.tags",
                    f"{len(str(node.get('tags')))} 字符超过上限 {ACE_CAPTION_MAX_CHARS}",
                )
            if not isinstance(bgm_seed, int):
                _add(
                    findings,
                    "ace_seed_randomized",
                    "TextEncodeAceStepAudio1.5",
                    "调用方未提供固定 seed（run_acestep 当前每轮随机），BGM 跨阶段不可复现",
                )
    return findings


def findings_text(findings: list[Finding]) -> str:
    if not findings:
        return "  拦截检查通过：0 error / 0 warn"
    order = {ERROR: 0, WARN: 1}
    lines = []
    for item in sorted(findings, key=lambda f: (order[f.level], f.rule, f.target)):
        lines.append(f"  {item}")
    errors = sum(1 for f in findings if f.level == ERROR)
    warns = len(findings) - errors
    lines.insert(0, f"  共 {errors} 条 error / {warns} 条 warn")
    return "\n".join(lines)


def enforce(findings: list[Finding], *, mode: str = "error", source: str = "project.json") -> None:
    """error 阻断渲染，warn 只打印；mode=warn 全部降级，mode=off 全部静默。"""
    if mode == "off":
        return
    errors = [f for f in findings if f.level == ERROR]
    warns = [f for f in findings if f.level == WARN]
    for item in warns:
        print(f"  [警告] {source}: {item}")
    if not errors:
        return
    if mode == "warn":
        for item in errors:
            print(f"  [警告·降级] {source}: {item}")
        return
    detail = "；".join(f"{f.rule}@{f.target}" for f in errors[:12])
    more = "" if len(errors) <= 12 else f"（另有 {len(errors) - 12} 条）"
    raise ValueError(
        f"{source}: 进 GPU 前拦截未通过，共 {len(errors)} 条 error —— {detail}{more}。"
        "请修正提示词/参数后重跑校验，或把 config.json 的 lint.prompt_lint 改为 \"warn\" 临时放行。"
    )


def main(argv: list[str] | None = None) -> int:
    import argparse

    ap = argparse.ArgumentParser(description="project.json 与工作流参数的 GPU 前拦截检查")
    ap.add_argument("project", help="project.json 路径")
    ap.add_argument("--workflows", default="", help="逗号分隔的 kind=path，如 t2i=workflows/t2i_comic_api.json")
    ap.add_argument("--mode", default="error", choices=("error", "warn", "off"))
    ap.add_argument(
        "--video-mode", default="i2va",
        choices=("i2va", "fl2va", "pika_ref2va"),
    )
    ap.add_argument("--production-kind", choices=("mv", "comic"),
                    help="指定实际生产入口，以便预检使用相同的 Pika 音轨用途")
    ap.add_argument("--out", default="", help="把完整报告写入文件（Windows 控制台中文会乱码）")
    args = ap.parse_args(argv)

    raw = Path(args.project).read_text(encoding="utf-8-sig")
    proj = json.loads(re.sub(r"^\ufeff", "", raw))
    findings = lint_project(proj, video_mode=args.video_mode, production_kind=args.production_kind)
    music = proj.get("music") or {}
    bgm_seed = music.get("seed") if isinstance(music, dict) else None
    for pair in filter(None, args.workflows.split(",")):
        kind, _, path = pair.partition("=")
        wf = json.loads(Path(path).read_text(encoding="utf-8-sig"))
        findings += lint_workflow(wf, kind.strip(), bgm_seed=bgm_seed)
    report = f"{args.project}\n{findings_text(findings)}"
    if args.out:
        Path(args.out).write_text(report, encoding="utf-8")
    print(report)
    try:
        enforce(findings, mode=args.mode, source=args.project)
    except ValueError as exc:
        print(f"  {exc}")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
