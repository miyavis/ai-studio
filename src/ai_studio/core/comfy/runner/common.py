"""Read target dimensions from a workflow template."""

from pathlib import Path
from ai_studio.core.comfy import client as comfy
from ai_studio.core.comfy.template import matches




def target_resolution(wf_path: Path) -> tuple[int, int] | None:
  if not wf_path.exists():
    return None
  wf = comfy.load_json_tolerant(wf_path)
  director = None
  fallback = None
  for node in wf.values():
    inputs = node.get("inputs", {}) or {}
    w, h = inputs.get("width"), inputs.get("height")
    if isinstance(w, int) and isinstance(h, int) and w > 0 and h > 0:
      pair = (w, h)
      if matches(node, "director"):
        director = pair
      elif fallback is None:
        fallback = pair
  return director or fallback
