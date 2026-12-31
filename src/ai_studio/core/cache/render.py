"""Stable fingerprints and seeds for historical render evidence."""
import hashlib
from pathlib import Path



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
