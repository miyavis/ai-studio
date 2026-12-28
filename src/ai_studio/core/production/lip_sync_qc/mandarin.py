"""Verify reviewed Mandarin bilabial closure events against the selected dialogue."""
from __future__ import annotations

from ai_studio.core.asset_tasks.ledger.storage import encoded, sha


def compare_closures(spec, scope, narration, fps, *, shot_frames):
    """Times refer to the already-trimmed audio. Do not infer phonemes from energy."""
    if (not isinstance(spec, dict) or set(spec) != {"approved", "lip_scope_id", "events"}
            or spec["approved"] is not True or spec["lip_scope_id"] != sha(encoded(scope))):
        raise ValueError("中文口型标注须绑定本次选片、说话人、原音和发声时窗")
    events = spec["events"]
    if (not isinstance(events, list) or not 1 <= len(events) <= 128
            or not isinstance(narration, str) or not narration.strip()):
        raise ValueError("需要中文台词及 1–128 个标注")
    rows = []
    previous_index = previous_time = -1
    duration = scope["audio"]["duration_seconds"]
    # Audio events belong to the speech window, visual events to the full edit
    # window. A late mouth closure is precisely the evidence we must retain.
    if type(shot_frames) is not int or shot_frames < 1 or type(fps) is not int or fps < 1:
        raise ValueError("需要有效的本镜剪辑帧数及帧率")
    for entry in events:
        if not isinstance(entry, dict) or set(entry) != {"index", "initial", "audio_time", "closed_frame"}:
            raise ValueError("缺少字序、声母、音轨时间或闭唇帧")
        index, initial, at, frame = (entry[k] for k in ("index", "initial", "audio_time", "closed_frame"))
        if (type(index) is not int or not previous_index < index < len(narration)
                or initial not in ("b", "p", "m") or type(at) not in (float, int)
                or not previous_time < at < duration or not any(a <= at < b for a, b in scope["windows"])
                or (frame is not None and (type(frame) is not int or not 0 <= frame < shot_frames))):
            raise ValueError("双唇音标注须按字序和音轨时间递增；音频位于发声范围，闭唇帧位于本镜剪辑帧窗")
        previous_index, previous_time = index, at
        delta = None if frame is None else round(frame / fps - at, 6)
        rows.append({**entry, "character": narration[index], "delta_seconds": delta,
                     "flag": "missing_closure" if delta is None else
                             "check_closure_timing" if abs(delta) >= .15 else None})
    return {"basis": "manual-bpm-initial-landmarks", "events": rows,
            "needs_review": True, "verified_pronunciation": False}
