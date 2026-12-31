"""Identity heuristics for historical keyframe evidence."""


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
