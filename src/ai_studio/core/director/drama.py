"""Optional authored performance and continuity for MV and comic shots.

Checks discrete declarations and approved reference pins, never biometric identity.
"""
from __future__ import annotations

from ai_studio.core.comfy.h3_grid import H3_MIN_GENERATION_FRAMES, director_render_frames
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
        item = _object(beat, "beat", (*_BEAT, "also", "marker"))
        step = {k: _text(item[k], k) for k in (*_BEAT, "marker") if k in item}
        if step.get("actor") not in actors or "action" not in step:
            raise ValueError("表演须指定出镜角色与可见动作")
        if "also" in item:
            reactions = _state(item["also"], "also")
            if not reactions or set(reactions) - (set(actors) - {step["actor"]}):
                raise ValueError("also 只允许本镜其他出镜角色的同步反应")
            step["also"] = reactions
        steps.append(step)
    if type(d.get("expected_cut", False)) is not bool:
        raise ValueError("expected_cut 须为布尔值")
    return {"group": group, "looks": actors, "beats": steps, "expected_cut": d.get("expected_cut", False),
            **{k: _state(d.get(k, {}), k) for k in ("entry", "exit", "changes")}}


def _cue_offset(label, timing):
    timing = timing or {}
    offsets = [m["offset_frame"] for m in timing.get("markers", []) if m["label"] == label]
    if len(offsets) != 1 or not 0 <= offsets[0] < timing["frames"]:
        raise ValueError(f"表演标记「{label}」须在本镜时间窗内唯一命中")
    return offsets[0]


def direction(shot, *, motion=False, timing=None, phase_frames=None):
    d = parse(shot)
    if not d:
        return ""
    lines = [f"{actor}: {look['identity']}, wearing {look['wardrobe']}."
             for actor, look in d["looks"].items()]
    if d["entry"]:
        lines.append("Opening: " + ", ".join(f"{k}: {v}" for k, v in sorted(d["entry"].items())) + ".")
    if motion:
        previous, last_phase = -1, None
        phases = ("As the shot opens", "Early in the shot", "Midway through the shot",
                  "Later in the shot", "As the shot ends")
        for i, b in enumerate(d["beats"]):
            prefix = "Then " if i else ""
            if "marker" in b:
                offset = _cue_offset(b["marker"], timing)
                if offset <= previous or (i and offset == 0):
                    raise ValueError("表演标记须按时间递增，同步反应请用 also")
                # Keep precise frames in route.timing. H3 takes natural motion cues.
                phase = offset * len(phases) // (phase_frames or timing["frames"])
                if phase != last_phase:
                    prefix = phases[phase] + ", "
                previous, last_phase = offset, phase
            cue = b["actor"] + ": " + b["action"]
            if "expression" in b:
                cue += ", expression: " + b["expression"]
            if "gaze" in b:
                cue += ", gaze: " + b["gaze"]
            lines.append(prefix + cue + ".")
            if "also" in b:
                lines.append("At the same time, " + "; ".join(
                    f"{k}: {v}" for k, v in sorted(b["also"].items())) + ".")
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


def motion_prompt(shot, base, *, timing=None, endpoints=False):
    cue = ""
    rendered = None
    if timing and timing.get("fps") == 24 and timing.get("frames", H3_MIN_GENERATION_FRAMES) < H3_MIN_GENERATION_FRAMES:
        # FL2VA is sampled across the whole take. Other routes retain a prefix.
        if endpoints:
            cue = ("Use one smooth, economical movement from the first frame to the last. "
                   "Avoid extra action or a second camera move during this short transition.")
        else:
            rendered = director_render_frames(timing["frames"])
            portion = timing["frames"] / rendered
            window = "opening third" if portion < .5 else "first half" if portion < 2/3 else "first two thirds"
            cue = (f"Make the key visual beat readable in the {window}. "
                   "Continue naturally afterward without a new action.")
    extra = direction(shot, motion=True, timing=timing, phase_frames=rendered)
    if cue:
        extra = (cue + " " + extra).strip()
    if not extra:
        return base
    if not isinstance(base, str) or not base.strip() or len(base) + len(extra) + 1 > 8192:
        raise ValueError("需要原动作提示词，含表演说明合计最多 8192 字符")
    return base.rstrip() + "\n" + extra


def handoff(rows, sid, observed):
    """Compare only observed facts, never fill missing observations from intent."""
    facts = _state(observed, "exit-state")
    current = parse(next(row["shot"] for row in rows if row["shot_id"] == sid))
    if not current or not facts:
        raise ValueError("记录剪出帧状态须有本镜 drama 和非空观察")
    for key, value in facts.items():
        if key in current["exit"] and current["exit"][key] != value:
            raise ValueError(f"镜 {sid} 实际 {key} 为「{value}」，与出镜「{current['exit'][key]}」不符，请复查本镜")
    # Preserve the immediate same-group handoff for callers, while checking
    # each observed field through cutaways and undeclared intermediate states.
    pending = dict(facts)
    result = {"observed_exit": facts, "next_shot_id": None}
    for row in rows:
        if row["shot_id"] <= sid:
            continue
        following = parse(row["shot"])
        if not following or following["group"] != current["group"]:
            continue
        if result["next_shot_id"] is None:
            result.update(next_shot_id=row["shot_id"], next_entry=following["entry"])
        for key, value in list(pending.items()):
            expected = following["entry"].get(key)
            if expected and expected != value and "state." + key not in following["changes"]:
                raise ValueError(f"镜 {sid} 实际 {key} 为「{value}」，与镜 {row['shot_id']} 入镜「{expected}」不符，请复查接戏")
            # Once the field has an explicit entry or exit, later states may
            # change. Do not infer those clips' observations from this one.
            if key in following["entry"] or key in following["exit"]:
                del pending[key]
        if not pending:
            break
    return result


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
            direction(shot, motion=True, timing=row.get("route", {}).get("timing"))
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
            elif not any(ref.get("reference_role", "identity") == "identity" for ref in refs):
                note("manual_identity", f"{actor} 缺少身份参考，服装图无法核验面部。")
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
            row["blocked_reasons"].append("镜头接戏：" + f["message"])
