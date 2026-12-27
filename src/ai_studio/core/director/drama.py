"""Optional authored performance and continuity for the comic director.

Checks discrete declarations and approved reference pins, never biometric identity.
"""
from __future__ import annotations

from .continuity import _object, _text

_FIELDS = {"group", "looks", "entry", "exit", "beats", "changes", "expected_cut"}
_BEAT = ("actor", "action", "expression", "gaze")


def _state(raw, label):
    value = _object(raw, label)
    if len(value) > 32:
        raise ValueError(f"{label} 最多 32 项")
    result = {_text(k, label): _text(v, label) for k, v in value.items()}
    if len(result) != len(value):
        raise ValueError(f"{label} 重复字段")
    return result


def parse(shot):
    spec = shot.get("production") or {}
    if not isinstance(spec, dict) or "drama" not in spec:
        return None
    d = _object(spec["drama"], "drama", _FIELDS)
    group = _text(d.get("group"), "drama.group")
    cast = shot.get("cast", [])
    if not isinstance(cast, list) or len(cast) > 16 or any(_text(k, "cast") != k for k in cast):
        raise ValueError("drama 要求明确的角色 ID")
    looks = _object(d.get("looks", {}), "looks")
    if set(looks) != set(cast) or len(cast) != len(looks):
        raise ValueError("looks 须逐一覆盖 cast，空镜使用空对象")
    actors = {}
    for key in sorted(looks):
        style = _object(looks[key], "look", {"identity", "wardrobe"})
        actors[key] = {k: _text(style.get(k), k) for k in ("identity", "wardrobe")}
    beats = d.get("beats", [])
    if not isinstance(beats, list) or len(beats) > 8:
        raise ValueError("表演须是最多八段的有序列表")
    steps = []
    for beat in beats:
        item = _object(beat, "beat", _BEAT)
        if item.get("actor") not in actors or "action" not in item:
            raise ValueError("表演须指定出镜角色与可见动作")
        steps.append({k: _text(item[k], k) for k in _BEAT if k in item})
    if type(d.get("expected_cut", False)) is not bool:
        raise ValueError("expected_cut 须为布尔值")
    return {"group": group, "looks": actors, "beats": steps, "expected_cut": d.get("expected_cut", False),
            **{k: _state(d.get(k, {}), k) for k in ("entry", "exit", "changes")}}


def direction(shot, *, motion=False):
    d = parse(shot)
    if not d:
        return ""
    lines = [f"{actor}: {look['identity']}, wearing {look['wardrobe']}."
             for actor, look in d["looks"].items()]
    if d["entry"]:
        lines.append("Opening: " + ", ".join(f"{k}: {v}" for k, v in sorted(d["entry"].items())) + ".")
    if motion:
        for i, b in enumerate(d["beats"]):
            cue = b["actor"] + ": " + b["action"]
            if "expression" in b:
                cue += ", expression: " + b["expression"]
            if "gaze" in b:
                cue += ", gaze: " + b["gaze"]
            lines.append(("Then " if i else "") + cue + ".")
        if d["exit"]:
            lines.append("End: " + ", ".join(f"{k}: {v}" for k, v in sorted(d["exit"].items())) + ".")
        speech = shot["production"].get("dialogue") or {}
        if not isinstance(speech, dict):
            raise ValueError("对白声明格式无效")
        if speech.get("mode") == "dialogue":
            lines.append(f"Only {speech['speaker']} speaks. Listeners keep their lips still.")
        elif speech.get("mode") in ("voiceover", "none") and d["looks"]:
            lines.append("Visible characters keep their lips still.")
    result = " ".join(lines)
    if len(result) > 4096:
        raise ValueError("表演说明超过 4096 字符，请缩短")
    return result


def motion_prompt(shot, base):
    extra = direction(shot, motion=True)
    if not extra:
        return base
    if not isinstance(base, str) or not base.strip() or len(base) + len(extra) + 1 > 8192:
        raise ValueError("需要原动作提示词，含表演说明合计最多 8192 字符")
    return base.rstrip() + "\n" + extra


def review(rows):
    """Track the last declared state through cutaways, scoped to a story group."""
    states, identities, references = {}, {}, {}
    findings = []
    for row in rows:
        sid = row["shot_id"]
        shot = row["shot"]

        def note(code, message, *, blocked=False, previous=None):
            findings.append(dict(shot_id=sid, previous_shot_id=previous, code=code,
                                 severity="blocked" if blocked else "review", message=message))

        try:
            d = parse(shot)
            if not d:
                note("untracked", "未声明本镜接戏信息，检查是否需要衔接。")
                continue
            direction(shot, motion=True)
        except (ValueError, TypeError, KeyError) as exc:
            note("invalid_drama", str(exc), blocked=True)
            continue
        group = d["group"]
        state = states.setdefault(group, {})
        used = set()

        def compare(memory, key, value, change):
            before = memory.get(key)
            if before and before[1] != value:
                why = d["changes"].get(change)
                note("planned_change" if why else "continuity_jump",
                     f"{change} 从「{before[1]}」变为「{value}」" + (f"（{why}）" if why else ""),
                     blocked=not why, previous=before[0])
                used.add(change)
            memory[key] = sid, value

        for k, v in d["entry"].items():
            compare(state, ("state", k), v, "state." + k)
        for k, v in d["exit"].items():
            state["state", k] = sid, v
        for actor, look in d["looks"].items():
            compare(identities, actor, look["identity"], "identity." + actor)
            compare(state, ("wardrobe", actor), look["wardrobe"], "wardrobe." + actor)
            refs = [ref for ref in row["assets"].get("refs", [])
                    if ref.get("kind") == "character" and ref.get("asset_id") == actor]
            if not refs:
                note("manual_identity", f"{actor} 仅有外观描述，请对照已选定妆核验面部和服装。")
            for ref in refs:
                role = ref.get("reference_role", "identity")
                view = ref.get("view", "default")
                slot = (group, actor, role, view, ref.get("expression"), look["wardrobe"], look["identity"])
                compare(references, slot, ref["sha256"], f"ref.{actor}.{role}.{view}")
        for key in sorted(set(d["changes"]) - used):
            note("unused_change", f"未匹配变化说明 {key}，请核对字段。")
        if d["looks"] and not d["beats"]:
            note("performance_missing", "核对人物动作、视线和情绪转折。")
    return {"basis": "authored-state-and-reference-pins", "identity_verified": False, "findings": findings}


def attach(plan):
    rows = plan["shots"]
    if not any(isinstance(r["shot"].get("production"), dict)
               and "drama" in r["shot"]["production"] for r in rows):
        return
    report = plan["drama_review"] = review(rows)
    index = {r["shot_id"]: r for r in rows}
    for f in report["findings"]:
        if f["severity"] == "blocked":
            row = index[f["shot_id"]]
            row["status"] = plan["status"] = "blocked"
            row["blocked_reasons"].append("漫剧接戏：" + f["message"])
