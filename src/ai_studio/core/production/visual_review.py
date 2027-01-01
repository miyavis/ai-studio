"""Actual visual GO attestations, pinned to one current rendered candidate.

No image semantics are inferred or approved by this module. The reviewer and
independent reviewer must have watched the real cut and record their findings.
"""
from __future__ import annotations

import json

from ai_studio.core.asset_tasks.ledger import storage
from . import pipeline as p
from .video_commands import _approved_video


def _path(plan_id, sid, aid):
    return f"output/production/video_visual_qc/{plan_id}/{sid:02d}-{aid}.json"


def _binding(plan, row, candidate):
    route = row["route"]
    layer = candidate.get("layer")
    if layer is not None:
        from .editorial_candidates import review_binding
        layer = review_binding(layer)
    generated = route["timing"]["frames"] if layer and layer.get("kind") == "editorial-replacement" else route["render_frames"]
    return {"plan_id": plan["plan_id"], "shot_id": row["shot_id"],
            "attempt_id": candidate["attempt_id"], "job_id": candidate.get("job_id"),
            "artifact": candidate["artifact"], "source_sha256": route["director_source"]["sha256"],
            "generated_frames": generated, "edit_frames": route["timing"]["frames"],
            **({"layer": layer} if layer is not None else {})}


def _note(value):
    return isinstance(value, str) and 0 < len(value.strip()) <= 4096


def supported_review(record):
    """The canonical new record requires two distinct observations; read legacy evidence."""
    if not isinstance(record, dict) or record.get("postproduction_required") is not None and record.get("postproduction_required") is not False:
        return False
    note = record.get("visual_notes") or record.get("actual_observation")
    if "observed_exit" in record:
        from ai_studio.core.director.drama import _state
        observed = record["observed_exit"]
        try:
            if record.get("schema_version") != 2 or not observed or _state(observed, "exit-state") != observed:
                return False
        except (ValueError, TypeError):
            return False
    schema = record.get("schema_version")
    if schema is not None and type(schema) is not int:
        return False
    if schema == 2:
        actual_notes, independent = record.get("visual_notes"), record.get("independent_notes")
        return (record.get("basis") == "declared-actual-video-observations"
                and record.get("dual_agent_visual") is True and _note(actual_notes)
                and _note(independent) and actual_notes.strip() != independent.strip())
    if record.get("schema_version") not in (None, 1):
        return False
    return (_note(note) and record.get("dual_agent_visual") is True
            and ("independent_notes" not in record or distinct_notes([note, record["independent_notes"]])))


def handoff_valid(record, sid, rows):
    if "observed_exit" not in record:
        return True
    from ai_studio.core.director import drama
    try:
        return bool(drama.handoff(rows, sid, record["observed_exit"]))
    except (ValueError, TypeError, KeyError, AttributeError, StopIteration):
        return False


def review_state(record, expected, *, digest, single_link, handoff_rows=None):
    """One validation for persisted visual evidence, independent of its consumer."""
    if not isinstance(record, dict) or record.get("visual_result") not in ("pass", "fail"):
        return "mismatch"
    schema = record.get("schema_version")
    if schema is not None and (type(schema) is not int or schema not in (1, 2)):
        return "mismatch"
    if schema == 2 and (p._sha(p._bytes(record)) != digest or not single_link):
        return "mismatch"
    if record.get("layer") != expected.get("layer") or "layer" in expected and schema != 2:
        return "mismatch"
    source = record.get("source_sha256", record.get("source_still_sha256"))
    if (source != expected["source_sha256"] or ("source_still_sha256" in record and record["source_still_sha256"] != source)
            or type(record.get("shot_id")) is not int
            or any(record.get(k) != v for k, v in expected.items() if k != "source_sha256")):
        return "mismatch"
    if record.get("visual_result") == "fail":
        return "fail"
    if record.get("postproduction_required") is not None and record.get("postproduction_required") is not False:
        return "postproduction_required"
    return "pass" if supported_review(record) and handoff_valid(record, expected["shot_id"], handoff_rows) else "needs_review"


def distinct_notes(notes):
    return (isinstance(notes, list) and len(notes) == 2 and all(_note(n) for n in notes)
            and notes[0].strip() != notes[1].strip())


def visual_go_proof(root, plan, row, candidate, *, verified_adoption=False):
    # adopted_candidates authenticates the original plan, route and approved
    # dual-observation evidence, including the original candidate bytes.
    if verified_adoption and candidate.get("adoption"):
        return {"adoption": candidate["adoption"]}
    if row["route"].get("route_id") != candidate.get("route_id"):
        return None
    expected = _binding(plan, row, candidate)
    rel = _path(expected["plan_id"], expected["shot_id"], expected["attempt_id"])
    try:
        raw = storage.bounded(root, rel, 64 << 10)
        record = json.loads(raw)
        digest = p._sha(raw)
        if review_state(record, expected, digest=digest,
                        single_link=storage.checked(root, rel).stat().st_nlink == 1,
                        handoff_rows=plan.get("shots")) != "pass":
            return None
        return {"path": rel, "sha256": digest, "single_link": record.get("schema_version") == 2}
    except (OSError, ValueError, TypeError, KeyError):
        return None


def visual_go(root, plan, row, candidate):
    return visual_go_proof(root, plan, row, candidate) is not None


def check_proofs(root, proofs):
    """Keep the exact selected new visual-go evidence stable through publication."""
    for proof in proofs:
        if "adoption" not in proof and ((proof["single_link"] and storage.checked(root, proof["path"]).stat().st_nlink != 1)
                or p._sha(storage.bounded(root, proof["path"], 64 << 10)) != proof["sha256"]):
            raise p.Blocked("正式视频视觉审核证据已变化，停止合成交付")


def record_go(project_dir, sid, aid, *, sha256, notes, independent_notes, exit_state=None):
    """Record explicit actual-view observations. Never synthesize an approval."""
    if not _note(notes) or not _note(independent_notes) or notes.strip() == independent_notes.strip():
        raise p.Blocked("需要主审核与独立复审各自的实际观看记录")
    root, project, plan, row, candidate = _approved_video(project_dir, sid, aid, allow_layer=True)
    if project["production"]["kind"] not in ("comic", "mv") or not row["route"].get("director_source"):
        raise p.Blocked("仅支持 MV 与漫剧的正式导演视频")
    if sha256 != candidate["artifact"]["sha256"]:
        raise p.Blocked("视频摘要与本次实际观看候选不一致")
    handoff = {}
    if exit_state is not None:
        from ai_studio.core.director import drama
        try:
            handoff = drama.handoff(plan["shots"], sid, exit_state)
        except ValueError as exc:
            raise p.Blocked(str(exc)) from exc
    attempts = p._receipts(root, plan["plan_id"], sid)
    qc = p._inspect(root, project, row, attempts, candidate)
    if (qc["status"] not in ("pass", "needs_review") or qc["metrics"]["objective_status"] != "pass"
            or any(a["status"] in ("submitted", "unconfirmed") for a in attempts)):
        raise p.Blocked("当前候选技术质检未通过或仍有未解决作业")
    binding = _binding(plan, row, candidate)
    record = {**binding, "schema_version": 2, "visual_result": "pass", "dual_agent_visual": True,
              "visual_notes": notes.strip(), "independent_notes": independent_notes.strip(),
              "basis": "declared-actual-video-observations"}
    if handoff:
        record["observed_exit"] = handoff["observed_exit"]
    raw = p._bytes(record)
    if len(raw) > 64 << 10:
        raise p.Blocked("视觉审核记录超过 64 KiB，请精简观察")
    rel = _path(binding["plan_id"], sid, aid)

    def guard():
        _, fresh, current, chosen, actual = _approved_video(root, sid, aid, allow_layer=True)
        if fresh != project or current != plan or chosen != row or actual != candidate:
            raise p.Blocked("审核登记期间候选、计划或审批已变化")
        if p._receipts(root, plan["plan_id"], sid) != attempts:
            raise p.Blocked("审核登记期间镜头作业已变化")

    storage.publish(root, rel, raw, guard=guard)
    return {"status": "reviewed", "path": rel, "record_sha256": p._sha(raw),
            "shot_id": sid, "attempt_id": aid, "visual_result": "pass", "automatically_verified": False,
            **handoff}
