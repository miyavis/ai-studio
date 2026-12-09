"""ACE-Step tag sanitizing shared by the MV and comic entry points."""
from __future__ import annotations

import re

VOCAL_CONFLICT_RE = re.compile(
    r",?\s*\b(no vocals|instrumental only|instrumental|solo piano intro)\b",
    re.IGNORECASE,
)
BPM_TAG_RE = re.compile(r",?\s*\b\d{2,3}\s*bpm\b", re.IGNORECASE)
KEY_TAG_RE = re.compile(r",?\s*\b[A-G][#b]?\s*(?:major|minor)\b", re.IGNORECASE)
TAG_KEYWORD_LIMIT = 12


def _strip_tag(tags: str, pattern: re.Pattern, reason: str) -> str:
  purged = pattern.sub("", tags).strip(", ")
  if purged != tags:
    print(f"  [参数净化] {reason}")
  return purged


def sanitize_music_tags(tags: str, has_lyrics: bool, bpm: int = 0, keyscale: str = "") -> str:
  clean = tags.strip()
  if has_lyrics and clean:
    clean = _strip_tag(
        clean, VOCAL_CONFLICT_RE, "已自动剔除与人声演唱冲突的 no vocals / instrumental 标签"
    )
  if clean and bpm:
    clean = _strip_tag(clean, BPM_TAG_RE, "速度已由 bpm 参数控制，已剔除 tags 中的 BPM 描述")
  if clean and keyscale:
    clean = _strip_tag(clean, KEY_TAG_RE, "调性已由 keyscale 参数控制，已剔除 tags 中的调性描述")
  count = len([t for t in clean.split(",") if t.strip()])
  if count > TAG_KEYWORD_LIMIT:
    print(f"  [提示] tags 共 {count} 项，超出官方建议的 5–12 个关键词，风格可能被稀释")
  return clean
