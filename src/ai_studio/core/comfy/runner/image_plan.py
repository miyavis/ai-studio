"""Keyframe identity, prompt bindings and cache keys."""

import json
import re
from pathlib import Path
from ai_studio.core.comfy import client as comfy
from ai_studio.core.cache.render import file_signature, fingerprint, is_fresh, stable_seed
from ai_studio.core.comfy.template import find_nodes, set_params
from .common import FORCE_SHOTS


def _norm_ws(text: str) -> str:
  return re.sub(r"[\s,.;:]+", " ", (text or "").lower()).strip()


def _is_anchor_shot(shot: dict, anchor: str) -> bool:
  """Determine whether a shot features the main anchor character."""
  if not anchor or "cast" in shot or shot.get("no_anchor"):
    return False
  low_p = str(shot.get("keyframe_t2i_prompt") or "").lower()
  if any(k in low_p for k in ("nobody", "no people", "empty room", "empty shot")):
    return False
  if any(
      k in low_p
      for k in (
          "another girl", "another boy", "girl below",
          "girl standing in the rubble", "stranger", "passerby",
          "silhouette of a long-haired",
      )
  ):
    return False
  return True


def _pick_bootstrap_anchor_sid(shots: list, anchor: str) -> int | None:
  """Pick the best shot to auto-generate character_ref.png when missing."""
  candidates = [s for s in shots if _is_anchor_shot(s, anchor)]
  if not candidates:
    return None
  # 优先挑选正脸/非背影且带口型的镜头作为定妆基准；其次选普通主角镜头
  for s in candidates:
    if s.get("lip_sync") is True:
      return int(s["shot_id"])
  for s in candidates:
    low_p = str(s.get("keyframe_t2i_prompt") or "").lower()
    if "back view" not in low_p and "behind" not in low_p:
      return int(s["shot_id"])
  return int(candidates[0]["shot_id"])


def _build_single_keyframe_task(
    shot: dict,
    *,
    base_wf: dict,
    wf_sig: str,
    keyframes_dir: Path,
    mode: str,
    anchor: str,
    norm_anchor: str,
    proj_style: str,
    proj_neg: str,
    ref_uploaded: str | None,
    ref_sig: str,
    frame_kind: str = "first",
    prompt_override: str | None = None,
    reference_image_path: Path | None = None,
    reference_image_paths: list[Path] | None = None,
    seed_override: int | None = None,
    bypass_cache: bool = False,
) -> tuple[str, tuple[int, dict, Path] | None, str | None]:
  """Build a single keyframe workflow task. Returns (status_tag, task_tuple, fingerprint)."""
  sid = shot["shot_id"]
  is_tail = frame_kind == "tail"
  dst = keyframes_dir / (f"{sid:03d}_end.png" if is_tail else f"{sid:03d}.png")
  raw_prompt = str(
      prompt_override if prompt_override is not None
      else shot.get("keyframe_t2i_prompt") or ""
  ).strip()
  low_p = raw_prompt.lower()
  norm_p = _norm_ws(raw_prompt)
  already_has_anchor = bool(norm_anchor and norm_anchor in norm_p)
  use_anchor = _is_anchor_shot(shot, anchor) and not already_has_anchor

  body = f"{raw_prompt.rstrip('.')}. {proj_style}" if proj_style else raw_prompt
  if mode == "mv":
    if "piano key" in low_p or "keyboard" in low_p:
      body += ", clean unmarked ivory and ebony piano keys with smooth blank surfaces"
    if "hand" in low_p or "finger" in low_p or "fingertip" in low_p:
      body += ", anatomically accurate five-fingered hand with natural relaxed joint proportions"
    t2i_prompt = f"{body.rstrip('.')}. Subject details: {anchor}" if use_anchor else body
  else:
    t2i_prompt = f"{anchor.rstrip('.')}. {body}" if use_anchor else body

  paths = list(reference_image_paths or ([] if reference_image_path is None else [reference_image_path]))
  effective_ref_sig = fingerprint(*(file_signature(p) for p in paths)) if reference_image_paths else (
      file_signature(reference_image_path) if reference_image_path else ref_sig)
  shot_ref = bool(paths or (ref_uploaded and "cast" not in shot and not shot.get("no_anchor")))
  if shot_ref:
    ref_prefix = (
        "Use <image1> as the opening frame of this shot; preserve its scene, subject identity, "
        "clothing and visual style while following the requested final-frame state. "
        if is_tail else
        "Use <image1> as the visual reference. Preserve the referenced subject's face, hair and outfit when present. "
    )
    if len(paths) > 1:
      ref_prefix += ("Additional reference images depict the approved people or scene. "
                     "Match their visual identity and setting, without replacing the primary composition. ")
    t2i_prompt = ref_prefix + t2i_prompt

  # 稳定种子仍包含 proj_neg，但断点续跑指纹排除 proj_neg，防止改全局负面词导致全片重渲
  cache_kind = "tailframe" if is_tail else "keyframe"
  seed = seed_override if seed_override is not None else stable_seed(
      cache_kind, mode, sid, t2i_prompt, anchor, proj_style, proj_neg, effective_ref_sig, wf_sig)
  fp = fingerprint(
      cache_kind, mode, sid, t2i_prompt, anchor, proj_style, effective_ref_sig, wf_sig, seed,
  )
  cache_key = f"tailframe_{sid}" if is_tail else f"keyframe_{sid}"
  if not bypass_cache and is_fresh(keyframes_dir, cache_key, fp, dst, force=sid in FORCE_SHOTS):
    return "skipped", None, fp

  wf = json.loads(json.dumps(base_wf))
  if shot_ref:
    uploaded = [comfy.upload_image(p) for p in paths] if paths else [ref_uploaded]
    images = {}
    for index, uploaded_ref in enumerate(uploaded, 1):
      ref_node = str(max(int(k) for k in wf if str(k).isdigit()) + 1)
      wf[ref_node] = {
          "class_type": "LoadImage",
          "inputs": {"image": uploaded_ref},
          "_meta": {"title": "首帧终点参考图" if is_tail else "已选参考图"},
      }
      images[f"image_{index}"] = [ref_node, 0]
    encoders = find_nodes(wf, "ref_image_text")
    if reference_image_paths and not encoders:
      raise RuntimeError("当前首帧工作流不支持参考图")
    for _key, node in encoders:
      node.setdefault("inputs", {})["images"] = images
      node["inputs"]["resolution"] = 1024
  for _key, node in find_nodes(wf, "text_encode"):
    meta_title = str(node.get("_meta", {}).get("title", "")).lower()
    if "neg" in meta_title:
      continue
    set_params(node, "prompt", t2i_prompt)
    if proj_neg:
      set_params(node, "negative", proj_neg)
  for node in wf.values():
    set_params(node, "seed", seed)
  comfy.set_output_prefix(wf, f"keyframe/{sid:03d}_end_" if is_tail else f"keyframe/{sid:03d}_")
  return "pending", (sid, wf, dst), fp
