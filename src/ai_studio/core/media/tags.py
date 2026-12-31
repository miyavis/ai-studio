"""Tag conflict patterns used by the approved music intent."""
from __future__ import annotations

import re

VOCAL_CONFLICT_RE = re.compile(
    r",?\s*\b(no vocals|instrumental only|instrumental|solo piano intro)\b",
    re.IGNORECASE,
)
BPM_TAG_RE = re.compile(r",?\s*\b\d{2,3}\s*bpm\b", re.IGNORECASE)
KEY_TAG_RE = re.compile(r",?\s*\b[A-G][#b]?\s*(?:major|minor)\b", re.IGNORECASE)
