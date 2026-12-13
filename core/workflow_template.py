"""Declarative mapping from logical render parameters to workflow nodes.

Injection sites should ask for a *role* (e.g. ``director``) and set *logical
parameters* (e.g. ``prompt``) instead of spelling out ComfyUI class names and
input keys inline. Renaming a node then only needs one entry in ``ROLE_RULES``
or ``PARAM_KEYS``, and the mapping is covered by offline tests.
"""


# Logical parameter -> candidate input keys, in priority order.
PARAM_KEYS = {
    "prompt": ("prompt", "global_prompt", "positive_prompt", "text"),
    "negative": ("negative_prompt",),
    "seed": ("seed",),
    "language": ("language",),
    "steps": ("steps",),
    "denoise": ("denoise",),
    "frames": ("total_frames", "num_frames", "frames", "length"),
    "duration": ("duration_sec", "duration", "seconds"),
    "tags": ("tags",),
    "lyrics": ("lyrics",),
    "bpm": ("bpm",),
    "keyscale": ("keyscale",),
    "audio_codes": ("generate_audio_codes",),
}

# Logical node role -> class-type match rules.
# "exact" wins immediately; "contains" is a substring fallback for custom nodes.
ROLE_RULES = {
    "acestep": {"exact": (), "contains": ("ACEStep", "Audio", "TextEncode")},
    "text_encode": {
        "exact": ("CLIPTextEncode", "TextEncodeQwenImage21", "TextEncodeAceStepAudio1.5"),
        "contains": ("Text",),
    },
    "ref_image_text": {"exact": ("TextEncodeQwenImage21",), "contains": ()},
    "director": {"exact": ("MiniMaxH3Director",), "contains": ()},
    "director_refine": {"exact": ("MiniMaxH3DirectorRefine",), "contains": ()},
    "scheduler": {"exact": ("pi-Flow Scheduler",), "contains": ()},
    "i2v_group": {"exact": (), "contains": ("GroupImageToVideo",)},
    "r2v_group": {"exact": (), "contains": ("GroupReferenceToVideo",)},
    "voice_design": {"exact": ("Qwen3VoiceDesign",), "contains": ()},
    "voice_custom": {"exact": ("Qwen3CustomVoice",), "contains": ()},
    "load_image": {"exact": ("LoadImage",), "contains": ()},
    "load_audio": {"exact": ("LoadAudio",), "contains": ()},
    "save": {"exact": (), "contains": ("Save", "VHS_", "VideoCombine")},
}


def node_class(node: dict) -> str:
  return str(node.get("class_type", ""))


def matches(node: dict, role: str) -> bool:
  rule = ROLE_RULES.get(role)
  if rule is None:
    raise KeyError(f"未知工作流节点角色：{role}")
  ctype = node_class(node)
  if ctype in rule["exact"]:
    return True
  return any(part in ctype for part in rule["contains"])


def find_nodes(wf: dict, role: str) -> list[tuple[str, dict]]:
  """Return ``(node_id, node)`` pairs matching a logical role."""
  return [(key, node) for key, node in wf.items() if matches(node, role)]


def input_keys(name: str) -> tuple[str, ...]:
  return PARAM_KEYS.get(name, (name,))


def has_param(node: dict, name: str) -> bool:
  inputs = node.get("inputs", {}) or {}
  return any(key in inputs for key in input_keys(name))


def set_param(node: dict, name: str, value) -> bool:
  """Set the first available input key for a logical parameter.

  Returns True when a matching key existed and was written.
  """
  inputs = node.setdefault("inputs", {})
  for key in input_keys(name):
    if key in inputs:
      inputs[key] = value
      return True
  return False


def set_params(node: dict, name: str, value) -> bool:
  """Set every present input key for a logical parameter (alias groups)."""
  inputs = node.setdefault("inputs", {})
  found = False
  for key in input_keys(name):
    if key in inputs:
      inputs[key] = value
      found = True
  return found
