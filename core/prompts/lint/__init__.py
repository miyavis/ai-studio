"""Public entry points for prompt lint."""
from .cli import main
from .diagnostics import Finding, enforce, findings_text, rules_covered
from .project import lint_project
from .rules import SPEAKER_NATIVE_LANGUAGE, SPEECH_SECONDS_PER_CHAR
from .text import (
    _estimate_speech_seconds,
    normalize_speaker_label,
    song_timed_lines,
    speaker_native_language,
)
from .workflow import lint_workflow

__all__ = [
    "Finding",
    "SPEAKER_NATIVE_LANGUAGE",
    "SPEECH_SECONDS_PER_CHAR",
    "enforce",
    "findings_text",
    "lint_project",
    "lint_workflow",
    "main",
    "normalize_speaker_label",
    "rules_covered",
    "song_timed_lines",
    "speaker_native_language",
]
