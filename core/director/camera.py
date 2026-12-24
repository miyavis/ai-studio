"""Strict, optional shot camera. XYZ in metres, +Z up, +X right, +Y forward."""
from __future__ import annotations

import math

# Ordered keys also fix the order of natural-language directions, regardless of JSON key order.
TERMS = {
    "shot_size": dict(establishing="establishing shot", wide="wide shot", full="full shot",
                      medium="medium shot", medium_close="medium close-up", close="close-up",
                      extreme_close="extreme close-up", insert="insert shot"),
    "angle": dict(eye_level="eye-level angle", low="low angle", high="high angle",
                  overhead="overhead angle", ground_level="ground-level camera", dutch="Dutch angle"),
    "view": dict(front="frontal view", three_quarter="three-quarter view", side="profile view",
                 back="rear view", over_shoulder="over-the-shoulder view", pov="point-of-view shot"),
    "subject_position": dict(center="subject in the centre", left="subject on the left",
                             right="subject on the right", rule_of_thirds_left="subject on the left third",
                             rule_of_thirds_right="subject on the right third"),
    "depth_of_field": dict(deep="deep depth of field", medium="moderate depth of field",
                           shallow="shallow depth of field"),
}
MOVEMENTS = {"locked", "pan", "tilt", "dolly_in", "dolly_out", "track", "arc", "handheld"}
OPTICS = {"focal_length_mm": (12, 150, 50), "sensor_width_mm": (1, 100, 36), "roll_deg": (-180, 180, 0)}
KEYS = set(TERMS) | set(OPTICS) | {"position", "target", "focus", "movement", "axis_group", "dialogue_axis", "allow_axis_cross"}
EPS_METRES = 1e-6


def _number(value, label, lo, hi):
    # Range first: very large JSON integers must fail cleanly, before float conversion.
    if type(value) not in (float, int) or not lo <= value <= hi:
        raise ValueError(f"camera.{label} must be a finite number in [{lo}, {hi}]")
    return float(value)


def _point(value, label):
    if not isinstance(value, list) or len(value) != 3:
        raise ValueError(f"camera.{label} must be [x, y, z] metres")
    return [_number(n, label, -1_000_000, 1_000_000) for n in value]


def normalize_camera(value: dict) -> dict:
    """Return a new canonical camera; semantic labels never invent a 3-D pose."""
    if not isinstance(value, dict):
        raise ValueError("shot.production.camera must be an object")
    unknown = sorted(map(str, set(value) - KEYS))
    if unknown:
        raise ValueError("unknown camera fields: " + ", ".join(unknown))
    out = {k: _number(value.get(k, default), k, low, high)
           for k, (low, high, default) in OPTICS.items()}
    for k, allowed in {**TERMS, "movement": MOVEMENTS}.items():
        if k in value:
            if not isinstance(value[k], str) or value[k] not in allowed:
                raise ValueError(f"camera.{k} must be one of: {', '.join(sorted(allowed))}")
            out[k] = value[k]
    for k in ("focus", "axis_group"):
        if k in value:
            v = value[k]
            if not isinstance(v, str) or not v.strip() or len(v) > 160 or not v.isprintable():
                raise ValueError(f"camera.{k} must be 1-160 printable characters")
            out[k] = v.strip()
    if ("position" in value) != ("target" in value):
        raise ValueError("camera.position and camera.target must be supplied together")
    if "position" in value:
        for k in ("position", "target"):
            out[k] = _point(value[k], k)
        if math.dist(out["position"], out["target"]) <= EPS_METRES:
            raise ValueError("camera.position and target must be distinct")
    if "dialogue_axis" in value:
        axis = value["dialogue_axis"]
        if not isinstance(axis, list) or len(axis) != 2:
            raise ValueError("camera.dialogue_axis must be two world points")
        a, b = [_point(pt, "dialogue_axis") for pt in axis]
        out["dialogue_axis"] = [a, b]
        if math.dist(a[:2], b[:2]) <= EPS_METRES:
            raise ValueError("camera.dialogue_axis has no horizontal extent")
    if "allow_axis_cross" in value:
        if type(value["allow_axis_cross"]) is not bool:
            raise ValueError("camera.allow_axis_cross must be a boolean")
        out["allow_axis_cross"] = value["allow_axis_cross"]
    return out


def still_direction(value: dict) -> str:
    """Build still-image instructions from explicitly authored fields only, never movement or XYZ."""
    camera = normalize_camera(value)
    words = [choices[camera[k]] for k, choices in TERMS.items() if k in camera]
    if "focus" in camera:
        words.append("focus on " + camera["focus"])
    if "focal_length_mm" in value:
        words.append(f"{camera['focal_length_mm']:g} mm lens")
    if "sensor_width_mm" in value:
        words.append(f"{camera['sensor_width_mm']:g} mm sensor width")
    if "roll_deg" in value:
        words.append(f"{camera['roll_deg']:g} degree camera roll")
    return ("Camera direction: " + "; ".join(words) + ".") if words else ""
