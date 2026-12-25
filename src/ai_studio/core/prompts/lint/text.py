"""Text normalization, speech estimates and prompt-length measurements."""
from __future__ import annotations

from ai_studio.core.prompts.h3 import has_song_vocals
from .rules import (
    CJK_RE,
    EN_WORD_RE,
    RATIO_RE,
    SLOW_SPEECH_SECONDS_PER_CHAR,
    SLOW_SPEECH_SECONDS_PER_EN_WORD,
    SPEAKER_ALIAS_KEYWORDS,
    SPEAKER_NATIVE_LANGUAGE,
    SPEECH_SECONDS_PER_CHAR,
    SPEECH_SECONDS_PER_EN_WORD,
    SPLIT_TERMS_RE,
    _TIMESTAMP_RE,
)
import re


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
