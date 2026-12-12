"""Content fingerprints for resumable rendering.

A cached image/video is only reused when the inputs that produced it are
unchanged. Storing the fingerprint next to the outputs keeps resume local to
each project and avoids reusing a stale shot after the prompt, duration, model
workflow or seed changed.
"""
import hashlib
import json
from pathlib import Path

CACHE_FILE = ".render_fingerprints.json"


def fingerprint(*parts) -> str:
  """Short stable digest of the values that determine a rendered shot."""
  h = hashlib.sha256()
  for part in parts:
    h.update(str(part).encode("utf-8", "replace"))
    h.update(b"\x1f")
  return h.hexdigest()[:24]


def stable_seed(*parts) -> int:
  """Reproducible ComfyUI seed for a given set of render inputs."""
  h = hashlib.sha256()
  for part in parts:
    h.update(str(part).encode("utf-8", "replace"))
    h.update(b"\x1f")
  return int(h.hexdigest()[:8], 16) % (2**32 - 2) + 1


def file_signature(path: Path) -> str:
  """Content digest of a source file (mtime can repeat on fast writes)."""
  path = Path(path)
  if not path.is_file():
    return ""
  h = hashlib.sha256()
  with path.open("rb") as fh:
    for chunk in iter(lambda: fh.read(1 << 20), b""):
      h.update(chunk)
  return h.hexdigest()[:24]


def workflow_signature(path: Path) -> str:
  """Digest of the workflow JSON: covers model and node-parameter changes."""
  path = Path(path)
  if not path.is_file():
    return ""
  return hashlib.sha256(path.read_bytes()).hexdigest()[:24]


def load_cache(directory: Path) -> dict:
  path = Path(directory) / CACHE_FILE
  if not path.is_file():
    return {}
  try:
    data = json.loads(path.read_text(encoding="utf-8-sig"))
    return data if isinstance(data, dict) else {}
  except Exception:
    return {}


def is_fresh(directory: Path, key: str, expected: str, dst: Path,
             force: bool = False) -> bool:
  """True only when the output exists and was produced by the same inputs.

  ``force`` lets a caller re-render a specific shot without disabling the
  fingerprint check for every other shot (config: ``render_cache.force_shots``).
  """
  if force:
    return False
  if not Path(dst).is_file():
    return False
  return load_cache(directory).get(key) == expected


def record(directory: Path, key: str, value: str) -> None:
  directory = Path(directory)
  directory.mkdir(parents=True, exist_ok=True)
  data = load_cache(directory)
  data[key] = value
  path = directory / CACHE_FILE
  path.write_text(
      json.dumps(data, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
      encoding="utf-8",
  )
