"""Authoritative read-only production timeline evidence for workbench clients.

The snapshot has already checked native artifacts, selections, and receipts. This
projection centralizes current-plan/count predicates, without evaluating media
again or granting any production approval. Delivery entries are indices into
the snapshot, so potentially large source selection manifests are not repeated.
"""
from __future__ import annotations

from collections import Counter

from .delivery import _hash

_FIELDS = {"go": "go_shots", "selected": "selected_shots", "candidate": "candidate_shots",
           "repair": "needs_repair_shots", "post": "postproduction_required_shots",
           "failed": "failed_shots", "running": "inflight_shots",
           "review": "review_required_shots", "pending": "pending_shots"}

def _rows(value):
    return value if isinstance(value, list) else []

def _record(value):
    return value if isinstance(value, dict) else {}

def _text(value):
    return isinstance(value, str) and bool(value.strip())

def _id(value):
    return type(value) is int and value > 0

def _count(value):
    if type(value) is int and value >= 0:
        return value
    if isinstance(value, list) and all(_id(i) for i in value):
        return len(set(value))
    return None

def _verified_stills(snapshot, director, shot_ids):
    proof = _record(_record(_record(snapshot.get("flow")).get("visual")).get("director_stills"))
    ids = _rows(proof.get("shot_ids"))
    if (director.get("phase") == "video" and _hash(director.get("frames_id"))
            and proof.get("verified") is True and proof.get("frames_id") == director["frames_id"]
            and _hash(proof.get("still_plan_id")) and shot_ids
            and type(proof.get("selected_count")) is int and proof["selected_count"] == len(shot_ids)
            and len(ids) == len(shot_ids) and all(_id(i) for i in ids) and set(ids) == set(shot_ids)):
        return {"count": len(shot_ids), "ids": ids}
    return None

def _progress(snapshot, formal, phase, shot_ids):
    progress = _record(snapshot.get("shot_progress"))
    if (formal.get("status") == "blocked" or formal.get("approval_status") != "approved"
            or phase not in ("stills", "video") or not shot_ids or progress.get("stage") != phase
            or progress.get("proof_status") != "verified" or not _hash(progress.get("plan_id"))
            or progress["plan_id"] != formal.get("plan_id") or _count(progress.get("total")) != len(shot_ids)):
        return None
    counts = {key: _count(progress.get(field)) for key, field in _FIELDS.items()}
    if any(n is not None and n > len(shot_ids) for n in counts.values()):
        return None
    return {"total": len(shot_ids), **counts}

def _delivery(snapshot, formal):
    delivery = _record(snapshot.get("delivery"))
    def verified(name):
        return [(i, row) for i, row in enumerate(_rows(delivery.get(name)))
                if isinstance(row, dict) and row.get("verified") is True
                and _hash(row.get("sha256")) and _text(row.get("path"))]

    exports, independent = verified("formal_exports"), verified("independent")
    def current(row, audio):
        return (delivery.get("status") == "verified" and row.get("current_plan") is True
                and _hash(formal.get("plan_id")) and row.get("plan_id") == formal["plan_id"]
                and formal.get("status") != "blocked" and formal.get("approval_status") == "approved"
                and (not audio or row.get("current_soundtrack") is True))

    def first(rows, *, audio=False, final=False):
        return next((i for i, row in rows if current(row, audio)
                     and (not final or row.get("visual_qc_go") is True)), None)

    master, final = first(exports, audio=True), first(independent, audio=True, final=True)
    visual, visual_final = first(exports), first(independent, final=True)
    status = ("accepted" if final is not None else "composed" if master is not None else
              "needs_recompose" if visual is not None or visual_final is not None else
              "blocked" if delivery.get("status") == "blocked" else
              "historical" if exports or independent else "none")
    return {"formal": [i for i, _ in exports], "independent": [i for i, _ in independent],
            "formal_status": status, "currentFormal": master, "currentFinal": final,
            "currentVisualFormal": visual, "currentVisualFinal": visual_final,
            "recorded": delivery.get("status") == "recorded" or bool(exports or independent),
            "blocked": delivery.get("status") == "blocked"}

def _video_completion(snapshot, formal, shot_ids, phase, progress, delivery, stills, comic):
    if phase != "video" or progress is None or _rows(formal.get("unresolved_attempts")):
        return None
    raw = _record(snapshot.get("shot_progress"))
    total = progress["total"]
    has_visual_delivery = (delivery["currentVisualFormal"] is not None
                           or delivery["currentVisualFinal"] is not None)
    all_go = (progress["go"] == total and progress["candidate"] == total
              and all(progress[key] == 0 for key in ("running", "repair", "failed", "review", "pending"))
              and raw.get("selection_status") != "multiple_exports")
    if has_visual_delivery:
        final_index = delivery["currentVisualFinal"]
        if snapshot.get("kind") == "mv" and final_index is not None:
            data = _record(snapshot.get("delivery"))
            final = data["independent"][final_index]
            export_id = final.get("export_id")
            exports = data["formal_exports"] if delivery["formal"] else []
            matched = (_hash(export_id) and any(
                exports[i].get("current_plan") is True and exports[i].get("plan_id") == formal["plan_id"]
                and exports[i].get("export_id") == export_id for i in delivery["formal"]))
            if (matched and raw.get("selection_status") == "verified"
                    and progress["selected"] == progress["candidate"] == total
                    and all(progress[key] == 0 for key in ("running", "repair", "failed", "pending"))
                    and all(type(progress[key]) is int for key in ("go", "post", "review"))
                    and progress["go"] + progress["post"] + progress["review"] == total):
                rows = [row for row in _rows(raw.get("shots")) if isinstance(row, dict)
                        and row.get("selected") is True and row.get("current") is True]
                statuses = [row.get("qc_status") for row in rows]
                if (len(rows) == total and all(_id(row.get("shot_id")) for row in rows)
                        and {row["shot_id"] for row in rows} == set(shot_ids)
                        and all(isinstance(x, str) for x in statuses)
                        and Counter(statuses) == Counter({state: progress[key] for state, key in
                            (("pass", "go"), ("postproduction_required", "post"), ("needs_review", "review"))})):
                    return "independent_mv"
        return "formal" if all_go and progress["selected"] == total else None
    if comic and stills and formal.get("approval_status") == "approved" and all_go:
        return "comic_go"
    return None

def timeline_evidence(snapshot):
    """Return a single fail-closed interpretation of the verified snapshot."""
    formal = _record(snapshot.get("production"))
    director = _record(_record(_record(snapshot.get("project")).get("production")).get("director"))
    phase = director.get("phase")
    shots = _rows(snapshot.get("shots"))
    ids = [row.get("shot_id") for row in shots if isinstance(row, dict)]
    if len(ids) != len(shots) or not all(_id(i) for i in ids) or len(set(ids)) != len(ids):
        ids = []
    comic = snapshot.get("kind") in ("comic", "animation")
    stills = _verified_stills(snapshot, director, ids)
    progress = _progress(snapshot, formal, phase, ids)
    delivery = _delivery(snapshot, formal)
    return {"version": 1, "phase": phase, "stills": stills, "progress": progress,
            "delivery": delivery, "video_completion":
                _video_completion(snapshot, formal, ids, phase, progress, delivery, stills, comic)}
