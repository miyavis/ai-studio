"""Bind an existing shot voice file to its exact dialogue inputs and bytes.

Filenames alone are never evidence of provenance. An unbound/changed file is
preserved until its owner explicitly confirms it or moves it out of the way.
"""
from __future__ import annotations

import hashlib
import json
import os
import tempfile
from pathlib import Path

_EXTENSIONS = (".flac", ".wav", ".mp3")


def _candidates(folder: Path, sid: int):
  return [p for ext in _EXTENSIONS
          if (p := folder / f"voice_{sid:03d}{ext}").is_file()]


def _record_path(folder: Path, sid: int) -> Path:
  return folder / f".voice_{sid:03d}.binding.json"


def _inputs(project: dict, shot: dict) -> str:
  # Narration may itself contain a speaker label. Include original values and
  # voice settings, not a normalized name which could alias a different actor.
  inputs = {"shot": {k: shot.get(k) for k in ("shot_id", "narration", "speaker", "emotion")},
            "voice": {k: project.get(k) for k in
                      ("voice_seed", "voice_design", "voice_presets", "tts_engine")}}
  encoded = json.dumps(inputs, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
  return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def _digest(path: Path) -> str:
  with path.open("rb") as handle:
    digest = hashlib.sha256()
    for block in iter(lambda: handle.read(1024 * 1024), b""):
      digest.update(block)
    return digest.hexdigest()


def bind_voice(path: Path, project: dict, shot: dict) -> None:
  """Record an explicitly confirmed input or a successfully completed output."""
  sid = shot["shot_id"]
  if (not str(shot.get("narration") or "").strip() or path not in _candidates(path.parent, sid)
      or path.stat().st_size <= 0):
    raise ValueError(f"镜 {sid} 无当前台词或有效音轨，无法绑定")
  record = {"version": 1, "inputs": _inputs(project, shot),
            "filename": path.name, "sha256": _digest(path)}
  tmp = None
  try:
    with tempfile.NamedTemporaryFile("w", dir=path.parent, encoding="utf-8", delete=False) as f:
      tmp = Path(f.name)
      json.dump(record, f, ensure_ascii=False)
    os.replace(tmp, _record_path(path.parent, sid))
  finally:
    if tmp:
      tmp.unlink(missing_ok=True)


def matching_voice(folder: Path, project: dict, shot: dict) -> Path | None:
  """Return only a verified current recording; never accept legacy filenames by default."""
  if not project.get("tts_enabled", True) or not str(shot.get("narration") or "").strip():
    return None
  sid = shot["shot_id"]
  try:
    rec = json.loads(_record_path(folder, sid).read_text(encoding="utf-8"))
    if not isinstance(rec, dict) or rec.get("version") != 1 or rec.get("inputs") != _inputs(project, shot):
      return None
    return next((p for p in _candidates(folder, sid)
                 if p.name == rec.get("filename") and p.stat().st_size > 0
                 and _digest(p) == rec.get("sha256")), None)
  except (OSError, ValueError, TypeError):
    return None


def existing_voices(folder: Path, sid: int) -> list[Path]:
  return _candidates(folder, sid)
