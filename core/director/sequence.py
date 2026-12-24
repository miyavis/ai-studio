"""Advisory checks on authored camera setups, never pixel- or performance-level judgements."""
from __future__ import annotations

import math
from .camera import EPS_METRES


def _point_match(a, b):
    return math.dist(a[:2], b[:2]) <= EPS_METRES


def _same_axis(first, second):
    a,b = first
    c,d = second
    return (_point_match(a,c) and _point_match(b,d)) or (_point_match(a,d) and _point_match(b,c))


def _side(line, p):
    # Signed perpendicular distance (metres) from the same directed XY line for both shots.
    a,b = line
    dx,dy = b[0]-a[0], b[1]-a[1]
    distance = (dx*(p[1]-a[1]) - dy*(p[0]-a[0])) / math.hypot(dx,dy)
    return 0 if abs(distance) <= EPS_METRES else (1 if distance > 0 else -1)


def review_sequence(shots):
    """Input: timeline-ordered (shot_id, normalized camera or None) pairs, including cutaways."""
    findings = []
    geometry = []
    previous = None

    def note(code, severity, ids, message):
        findings.append(dict(code=code, severity=severity, shot_ids=ids, message=message))

    for sid, cam in shots:
        if cam is None:
            previous = None
            continue
        if "position" in cam:
            p,t = cam["position"],cam["target"]
            distance = math.dist(p,t)
            ratio = cam["sensor_width_mm"] / cam["focal_length_mm"]
            geometry.append(dict(shot_id=sid, target_distance_m=round(distance, 6),
                                 horizontal_fov_deg=round(math.degrees(2 * math.atan(ratio / 2)), 4),
                                 frame_width_at_target_m=round(distance * ratio, 6)))
            # Facing at or above the horizon is incompatible with *looking down* from overhead.
            if cam.get("angle") == "overhead" and p[2] <= t[2]:
                note("angle_geometry", "warning", [sid],
                     "标注为俯顶镜头，但显式机位没有向下看；请核对机位与目标。")
        if cam.get("view") == "over_shoulder":
            note("eyeline_review", "info", [sid],
                 "过肩镜头：请人工核对前景肩的位置、人物视线和反打方向；未分析成片。")
        if cam.get("shot_size") == "insert" or not all(k in cam for k in ("axis_group","dialogue_axis","position")):
            previous = None
            continue
        if previous:
            prev_sid, prev = previous
            line = prev["dialogue_axis"]
            if prev["axis_group"] == cam["axis_group"] and _same_axis(line, cam["dialogue_axis"]):
                if _side(line, prev["position"]) * _side(line, cam["position"]) == -1:
                    if cam.get("allow_axis_cross"):
                        note("intentional_axis_cross", "info", [prev_sid,sid], "显式允许进入本镜时跨越对话轴。")
                    else:
                        note("axis_cross", "warning", [prev_sid,sid],
                             "相邻机位位于同一对话轴两侧；请确认反打方向或明确允许有意跨轴。")
        previous = sid, cam
    return {"basis":"authored-camera-only", "geometry":geometry, "findings":findings}
