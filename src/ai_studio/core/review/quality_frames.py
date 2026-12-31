"""Still-frame review inputs, candidate rendering and approved-frame promotion."""
from __future__ import annotations

from pathlib import Path

from ai_studio.core.cache.render import stable_seed

from .quality_contract import (
    STAGES, QualityPending, _valid_seed, context_id, digest,
    enabled, preview_settings, wait_message,
)


def save_history(store, stage, sid, spec, history, comfy_output, params=None):
    """Preserve every compatible output instead of overwriting the last file."""
    root = Path(comfy_output).resolve()
    out = []
    for node in history.get("outputs", {}).values():
        keys = ("videos", "gifs", "images") if stage == "video" else ("images",)
        for key in keys:
            for item in node.get(key, []) or []:
                candidate = (root / item.get("subfolder", "") / item.get("filename", "")).resolve()
                if not candidate.is_relative_to(root) or not candidate.is_file():
                    continue
                # Workflow saves PNG/MP4; other formats cannot be silently renamed.
                expected = ".mp4" if stage == "video" else ".png"
                if candidate.suffix.lower() != expected:
                    continue
                out.append(store.save(stage, sid, spec, candidate, params))
    return out


def _uses_global_reference(project, shot):
    """Explicit per-shot casting (even an empty cast) overrides the global identity."""
    from ai_studio.core.comfy.runner.image_plan import _is_anchor_shot
    anchor = str(project.get("character_anchor") or "").strip()
    if shot.get("visual_ref_image") or "cast" in shot or shot.get("no_anchor"):
        return False
    return _is_anchor_shot(shot, anchor) if anchor else bool(project.get("character_ref_image"))


def _shot_refs(project, shot, root, anchor_ref):
    from .quality import _resolve_reference
    from .storyboard import resolve_shot_references
    result = []
    explicit = _resolve_reference(root, shot.get("visual_ref_image"))
    if explicit:
        if not explicit.is_file():
            raise FileNotFoundError(f"镜头参考图不存在: {explicit}")
        result.append(explicit)
    result.extend(resolve_shot_references(project, shot, root))
    if anchor_ref and _uses_global_reference(project, shot):
        result.insert(0, anchor_ref)
    # Limit reference count to what the reviewed workflow can support; never silently truncate.
    result = list(dict.fromkeys(Path(p).resolve() for p in result))
    if len(result) > 3:
        raise ValueError("每镜最多 3 张资产参考图；请先选择最重要的角色/场景参考")
    return result


def approved_opening(store, project, shot, frame):
    """Check the reviewed candidate, its live inputs and the promoted bytes."""
    from .storyboard import _verify_brief
    sid = shot["shot_id"]
    chosen = store.selected("image", sid)
    if not chosen or not frame.is_file() or digest(frame) != chosen["sha256"]:
        raise QualityPending(f"第 {sid} 镜需要当前已选择且已晋升的首帧")
    if "shot" in chosen.get("params", {}) or "visual_review_key" in chosen.get("params", {}):
        preview = store.selected("preview", sid)
        try:
            if preview:
                _verify_brief(project, shot, "preview", store.root, store, preview, None)
            _verify_brief(project, shot, "image", store.root, store, chosen, preview)
        except (ValueError, OSError) as exc:
            raise QualityPending(f"第 {sid} 镜首帧输入已变化：{exc}") from exc
    return chosen


def _frame_context(project, shot, keyframes_dir, mode, stage, store, wf_sig, anchor_ref):
    """Derive the renderer's exact still inputs without building or submitting a graph."""
    from ai_studio.core.prompts.h3 import resolve_shot_cast, tailframe_prompt

    root = store.root
    anchor = str(project.get("character_anchor") or "").strip()
    style = str(project.get("style_suffix") or "")
    neg = str(project.get("negative_prompt") or "")
    sid = 0 if stage == "anchor" else shot["shot_id"]
    if stage == "anchor":
        refs, override = [], str(project.get("quality", {}).get("anchor_prompt") or
                                  shot.get("keyframe_t2i_prompt") or anchor)
    elif stage == "tail":
        refs, override = [keyframes_dir / f"{sid:03d}.png"], tailframe_prompt(shot, project)
        if not override:
            raise ValueError(f"第 {sid} 镜缺失尾帧提示词")
        approved_opening(store, project, shot, refs[0])
    else:
        refs, override = _shot_refs(project, shot, root, anchor_ref), None
        if stage == "image":
            preview = store.selected("preview", sid)
            if not preview:
                raise wait_message("preview", [sid])
            # Guide the full render by the reviewed composition plus asset references.
            refs = [preview["path"], *refs]
    asset_notes = []
    asset_defs = project.get("visual_assets") or {}
    casting = resolve_shot_cast(project, shot)
    explicit_cast = stage != "anchor" and casting.members is not None
    effective_anchor = "" if explicit_cast else anchor
    if explicit_cast:
        asset_notes.append(casting.frame_clause().rstrip("."))
    if shot.get("scene_id"):
        scene_id = shot["scene_id"]
        asset = asset_defs.get("scenes", {}).get(scene_id, {})
        notes = [str(asset.get(k) or "").strip() for k in ("name", "description", "outfit")]
        if any(notes):
            asset_notes.append(f"{scene_id}: " + "; ".join(v for v in notes if v))
    if asset_notes and stage != "anchor":
        override = (override if override is not None else str(shot.get("keyframe_t2i_prompt") or "")) + (
            ". Approved asset details: " + ". ".join(asset_notes))
    for ref in refs:
        if not Path(ref).is_file():
            raise FileNotFoundError(f"参考图不存在：{ref}")
    refs = list(dict.fromkeys(Path(p).resolve() for p in refs))
    cfg = preview_settings(project) if stage == "preview" else None
    visual_inputs = {k: shot.get(k) for k in (
        "shot_id", "keyframe_t2i_prompt", "endframe_t2i_prompt", "no_anchor",
        "visual_ref_image", "cast", "scene_id", "negative_prompt")}
    params = {"shot": visual_inputs, "prompt_override": override, "style": style,
              "negative": shot.get("negative_prompt") or neg, "anchor": effective_anchor,
              "workflow": wf_sig, "mode": mode, "preview": cfg,
              "refs": [{"path": str(p), "sha256": digest(p)} for p in refs]}
    if stage in ("preview", "image"):
        from .storyboard import visual_review_key
        params["visual_review_key"] = visual_review_key(project, shot, stage)
    ctx = context_id(params)
    requested_seeds = shot.get("quality_seeds") or {}
    if not isinstance(requested_seeds, dict):
        raise ValueError("quality_seeds 必须为阶段 → seed 的对象")
    seed = _valid_seed(requested_seeds[stage]) if stage in requested_seeds else stable_seed("quality-image", mode, stage, sid)
    ctx = context_id(ctx, seed)
    return sid, ctx, seed, params, refs, override, effective_anchor


def validate_quality_project(project, root):
    from .quality import _resolve_reference
    if not enabled(project):
        return
    preview_settings(project)
    if "storyboard_review" in project["quality"] and not isinstance(project["quality"]["storyboard_review"], bool):
        raise ValueError("quality.storyboard_review 必须为布尔值")
    from .storyboard import resolve_shot_references
    explicit = _resolve_reference(root, project.get("character_ref_image"))
    if explicit and not explicit.is_file():
        raise FileNotFoundError("指定的 character_ref_image 不存在")
    from .storyboard import _ordered_shots
    for shot in _ordered_shots(project):
        if not str(shot.get("keyframe_t2i_prompt") or "").strip():
            raise ValueError(f"第 {shot.get('shot_id')} 镜缺少首帧提示词")
        values = shot.get("quality_seeds") or {}
        if not isinstance(values, dict) or any(k not in STAGES for k in values):
            raise ValueError("quality_seeds 必须为有效阶段的 seed 对象")
        for seed in values.values():
            _valid_seed(seed)
        resolve_shot_references(project, shot, root)
        reference = _resolve_reference(root, shot.get("visual_ref_image"))
        if reference and not reference.is_file():
            raise FileNotFoundError(f"镜头专用参考图不存在: {reference}")
