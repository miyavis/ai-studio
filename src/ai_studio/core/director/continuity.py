"""Authored continuity rules; no inference from finished pixels."""
from __future__ import annotations

from ai_studio.core.production.qwen_visual import ordered_requests


def _object(value, label, keys=None):
    if not isinstance(value, dict) or (keys is not None and set(value) - set(keys)):
        raise ValueError(f"invalid continuity {label}")
    return value


def _text(value, label):
    if (not isinstance(value, str) or not value.strip() or len(value) > 256
            or any(ord(c) < 32 for c in value)):
        raise ValueError(f"continuity {label} must be nonempty single-line text (max 256 characters)")
    return value.strip()


def _props(raw):
    props = _object(raw, "props")
    if len(props) > 32:
        raise ValueError("continuity props allow at most 32 entries")
    out = {}
    for key, value in props.items():
        name = _text(key, "prop id")
        if name in out:
            raise ValueError("duplicate continuity prop id")
        out[name] = _text(value, "prop state")
    return dict(sorted(out.items()))


def _previous_pose(project, shot, group):
    # Same ordering as editorial timing. Cuts to ungrouped/different groups reset the link.
    shots = project.get("shots", [shot])
    ids = [s.get("shot_id") if isinstance(s, dict) else None for s in shots] if isinstance(shots, list) else []
    if not all(type(sid) is int and sid > 0 for sid in ids) or len(set(ids)) != len(ids) or shot["shot_id"] not in ids:
        raise ValueError("continuity requires a unique positive shot_id in project.shots")
    previous = max((s for s in shots if s["shot_id"] < shot["shot_id"]),
                   key=lambda s: s["shot_id"], default=None)
    if previous is None:
        return None
    prod = previous.get("production")
    prior = prod.get("continuity") if isinstance(prod, dict) else None
    if not isinstance(prior, dict) or not isinstance(prior.get("group"), str) or prior["group"].strip() != group:
        return None
    if "end_pose" in prior:
        return {"shot_id": previous["shot_id"], "end_pose": _text(prior["end_pose"], "previous end_pose")}
    return None


def _requests(slots, cast, scene_id, *, from_baseline):
    # A group may cover actors temporarily out of shot, but never switch to a different scene.
    if not isinstance(slots, list) or not 1 <= len(slots) <= 16:
        raise ValueError("continuity reference_slots needs 1–16 approved asset selectors")
    active = []
    allowed = {
        "identity": {"view", "outfit", "expression", "version"},
        "wardrobe": {"view", "outfit", "expression", "version"},
        "scene": {"view", "version"},
    }
    for slot in slots:
        slot = _object(slot, "reference slot")
        role = _text(slot.get("role"), "reference role")
        if role not in allowed or set(slot) - {"role", "asset_id"} - allowed[role]:
            raise ValueError("invalid continuity reference role or selector")
        key = _text(slot.get("asset_id"), "reference asset_id")
        if role == "wardrobe" and "outfit" not in slot:
            raise ValueError("continuity wardrobe slot requires an outfit selector")
        clean = dict(role=role, asset_id=key)
        clean.update({k: _text(slot[k], k) for k in sorted(allowed[role] & slot.keys())})
        if from_baseline and role != "scene" and key not in cast:
            continue
        active.append(clean)
    return ordered_requests({"reference_slots": active}, cast, scene_id, continuity=True)


def resolve_continuity(project, shot):
    """Validate authoring without reading files; return state and asset requests."""
    opts = shot.get("production")
    if not isinstance(opts, dict) or "continuity" not in opts:
        return None, None
    settings = _object(opts.get("assets", {}), "shot.production.assets")
    cast = shot.get("cast", [])
    if (not isinstance(cast, list) or any(not isinstance(a, str) or not a.strip() for a in cast)
            or len(set(cast)) != len(cast)):
        raise ValueError("continuity requires distinct valid cast IDs")
    scene_id = _text(shot["scene_id"], "scene_id") if shot.get("scene_id") is not None else None
    authored = _object(opts["continuity"], "shot", ("group", "start_pose", "end_pose", "change"))
    group = _text(authored.get("group"), "group")
    production = _object(project.get("production"), "project.production")
    if production.get("enabled") is not True:
        raise ValueError("continuity requires project.production.enabled=true")
    root = _object(production.get("continuity"), "production", ("groups",))
    groups = _object(root.get("groups"), "groups")
    baseline = _object(groups.get(group), f"group {group!r}", ("reference_slots", "props", "lighting"))
    if {"characters", "scene", "reference_slots", "repair", "storyboard_frame"} & settings.keys():
        raise ValueError("continuity requires stills with its locked references; separate conflicting asset selectors, source or repair")
    changed = None
    override = {}
    fields = {"reference_slots", "props", "lighting", "allow_pose_jump"}
    if "change" in authored:
        override = _object(authored["change"], "change", fields | {"approved", "reason"})
        if override.get("approved") is not True or not (fields & override.keys()):
            raise ValueError("continuity change requires explicit approval and at least one change")
        if "allow_pose_jump" in override and override["allow_pose_jump"] is not True:
            raise ValueError("continuity change.allow_pose_jump must be true when specified")
        changed = {"reason": _text(override.get("reason"), "change.reason"),
                   "fields": sorted(fields & override.keys())}
    slots = override.get("reference_slots", baseline.get("reference_slots"))
    requests = _requests(slots, cast, scene_id, from_baseline="reference_slots" not in override)
    props = _props(override.get("props", baseline.get("props", {})))
    values = {"group": group, "props": props}
    if "lighting" in baseline or "lighting" in override:
        values["lighting"] = _text(override.get("lighting", baseline.get("lighting")), "lighting")
    for field in ("start_pose", "end_pose"):
        if field in authored:
            values[field] = _text(authored[field], field)
    previous = _previous_pose(project, shot, group)
    if previous:
        if previous["end_pose"] != values.get("start_pose") and override.get("allow_pose_jump") is not True:
            raise ValueError(f"continuity shot {previous['shot_id']} end_pose does not match this shot's start_pose; "
                             "declare the same pose or approve an explained jump")
        values["previous_pose"] = previous
    if changed:
        values["change"] = changed
    return values, requests


def still_continuity(values):
    """Visual instructions for the positive still prompt, not quality claims."""
    lines = []
    if values.get("props"):
        lines.append("Keep these props: " + "; ".join(f"{k}: {v}" for k, v in values["props"].items()) + ".")
    if "lighting" in values:
        lines.append("Keep the lighting: " + values["lighting"] + ".")
    if "start_pose" in values:
        lines.append("Match the starting pose: " + values["start_pose"] + ".")
    return "Continuity direction:\n" + "\n".join(lines) if lines else ""


def review_continuity(rows):
    """Report declared and bound evidence only; pixels still need human review."""
    shots = []
    findings = []
    for row in sorted(rows, key=lambda item: item["shot_id"]):
        opts = row["shot"].get("production")
        if not isinstance(opts, dict) or "continuity" not in opts:
            continue
        sid = row["shot_id"]
        route = row["route"]
        assets = row["assets"]
        authored = assets.get("continuity", {})
        refs = [{k: ref[k] for k in ("binding", "asset_id", "reference_role", "path", "sha256", "outfit",
                                    "version", "view", "expression") if k in ref} for ref in assets["refs"]]
        shots.append({"shot_id": sid, "authored": authored, "references": refs,
                      "reference_status": ("bound" if route.get("status") == "ready"
                                           and route.get("continuity", {}).get("reference_status") == "bound"
                                           else "blocked")})
        if row["status"] != "ready":
            findings.append({"shot_id": sid, "code": "continuity_blocked", "status": "blocked",
                             "message": "; ".join(row["blocked_reasons"])})
        if authored.get("change"):
            findings.append({"shot_id": sid, "code": "authored_change", "status": "review",
                             "message": authored["change"]["reason"]})
    if shots:
        return {"basis": "authored-and-bound-inputs-not-pixels", "shots": shots, "findings": findings}
    return None
