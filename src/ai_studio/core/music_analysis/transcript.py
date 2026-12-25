"""Exact selected-song timestamp provenance and repeat-aware lyric reconciliation."""
from __future__ import annotations

import json
import math
import unicodedata

from ai_studio.core.asset_tasks.ledger import storage

MAX_SEGMENTS = 512
MAX_TEXT = 512


def _read_seconds(value, label, duration):
    if type(value) not in (int, float) or not math.isfinite(value) or not 0 <= value <= duration:
        raise ValueError(f"字幕 {label} 超出当前定稿音轨")
    return float(value)


def normalize_segments(raw, duration):
    if not isinstance(raw, list) or len(raw) > MAX_SEGMENTS:
        raise ValueError(f"字幕应为至多 {MAX_SEGMENTS} 条已排序时间段")
    result, cursor = [], 0.
    for seg in raw:
        if not isinstance(seg, dict) or set(seg) != {"start_seconds", "end_seconds", "text"}:
            raise ValueError("字幕条目必须含 start_seconds/end_seconds/text 三个字段")
        start = _read_seconds(seg["start_seconds"], "起点", duration)
        end = _read_seconds(seg["end_seconds"], "末端", duration)
        text = seg["text"]
        if (start < cursor or not start < end or math.floor(start * 1000 + .5) >= math.floor(end * 1000 + .5)
                or not isinstance(text, str) or not text.strip() or len(text) > MAX_TEXT or not text.isprintable()):
            raise ValueError("字幕区间重叠、空白、低于毫秒精度或正文无效；请核对原始识别结果")
        result.append({"start_seconds": start, "end_seconds": end, "text": text.strip()})
        cursor = end
    return result


def import_segments(root, rel, audio):
    rel = storage.relative(rel)
    path = storage.checked(root, rel)
    if path.suffix.lower() != ".json" or path.stat().st_nlink != 1:
        raise ValueError("仅接受工程内独立 JSON 授权本地字幕")
    raw = storage.bounded(root, rel, 2 << 20)
    def unique(items):
        result = {}
        for k, v in items:
            if k in result:
                raise ValueError("字幕 JSON 禁止重复字段")
            result[k] = v
        return result
    def invalid(v):
        raise ValueError(f"字幕 JSON 禁止无效数字 {v}")
    record = json.loads(raw, object_pairs_hook=unique, parse_constant=invalid)
    if (not isinstance(record, dict) or set(record) != {"schema_version", "audio_sha256", "approval_id", "segments"}
            or type(record["schema_version"]) is not int or record["schema_version"] != 1
            or record["audio_sha256"] != audio["sha256"] or record["approval_id"] != audio["approval_id"]):
        raise ValueError("字幕不是绑定当前锁定音轨摘要及 approval_id 的时间标注文件")
    return normalize_segments(record["segments"], audio["duration"]), {"sha256": storage.sha(raw), "relpath": rel}


def _norm(s):
    return "".join(ch for ch in unicodedata.normalize("NFKC", s).casefold() if ch.isalnum())


def align_lyrics(lyrics, segments):
    """Monotonic exact normalized matches of 1–3 adjacent lines to a recognized segment.

    Repeated choruses are separate ordered occurrences. No interpolation,
    time stretching, or fabricated captions on absent recognition evidence.
    """
    lines = [line.strip() for line in str(lyrics or "").splitlines()
             if line.strip() and not line.strip().startswith(("[", "(", "（"))]
    if len(lines) > 512 or any(len(line) > MAX_TEXT for line in lines):
        raise ValueError("歌词过长，无法在有界范围内核对")
    normalized = [_norm(line) for line in lines]
    # Index possible contiguous groups (exact matching; punctuation irrelevant).
    groups = {}
    for i in range(len(lines)):
        for count in (1, 2, 3):
            if i + count <= len(lines):
                key = "".join(normalized[i:i + count])
                if key:
                    groups.setdefault(key, []).append((i, count))
    # DP over lyric positions: choose greatest number of exact recognized
    # segments, then greatest count of matched lines. Skip only; never fill.
    n = len(lines)
    scores = [(0, 0)] * (n + 1)
    histories = [()] * (n + 1)
    for index, segment in enumerate(segments):
        next_scores = scores.copy()
        next_histories = histories.copy()
        for i, count in groups.get(_norm(segment["text"]), ()):
            end = i + count
            score = (scores[i][0] + 1, scores[i][1] + count)
            if score > next_scores[end]:
                next_scores[end] = score
                next_histories[end] = histories[i] + ((index, i, count),)
        for j in range(1, n + 1):
            if next_scores[j - 1] >= next_scores[j]:
                next_scores[j], next_histories[j] = next_scores[j - 1], next_histories[j - 1]
        scores, histories = next_scores, next_histories
    matches = {idx: (start, count) for idx, start, count in histories[-1]}
    cues, uncertain = [], []
    for i, seg in enumerate(segments):
        text = seg["text"]
        if i in matches:
            begin, count = matches[i]
            joined = " ".join(lines[begin:begin + count])
            if len(joined) <= MAX_TEXT:
                text = joined
        elif lines:
            uncertain.append(i + 1)
        cues.append({**seg, "text": text})
    return cues, {"matched_segments": len(matches), "matched_lyric_lines": scores[-1][1],
                  "authored_lyric_lines": n, "unmatched_segment_indices": uncertain,
                  "match_basis": "monotonic-exact-normalized-groups-no-inferred-timestamps"}
