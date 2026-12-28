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
    return {"plan_id": plan["plan_id"], "shot_id": row["shot_id"],
            "attempt_id": candidate["attempt_id"], "job_id": candidate.get("job_id"),
            "artifact": candidate["artifact"], "source_sha256": route["director_source"]["sha256"],
            "generated_frames": route["render_frames"], "edit_frames": route["timing"]["frames"]}


def _note(value):
    return isinstance(value, str) and 0 < len(value.strip()) <= 4096


def supported_review(record):
    """The canonical new record requires two distinct observations; read legacy evidence."""
    if not isinstance(record, dict):
        return False
    note = record.get("visual_notes") or record.get("actual_observation")
    if record.get("schema_version") == 2:
        actual_notes, independent = record.get("visual_notes"), record.get("independent_notes")
        return (record.get("basis") == "declared-actual-video-observations"
                and record.get("dual_agent_visual") is True and _note(actual_notes)
                and _note(independent) and actual_notes.strip() != independent.strip())
    if record.get("schema_version") not in (None, 1):
        return False
    return (_note(note) and (record.get("dual_agent_visual") is True or
                           (record.get("schema_version") == 1 and "dual_agent_visual" not in record
                            and _note(record.get("actual_observation")))))


def visual_go_proof(root, plan, row, candidate, *, verified_adoption=False):
    # adopted_candidates already authenticates the exact original visual GO
    # record or approved independent notes, full route and candidate SHA.
    # The existing compose guard also rechecks the original adoption evidence.
    if verified_adoption and candidate.get("adoption"):
        return {"adoption": candidate["adoption"]}
    expected = _binding(plan, row, candidate)
    rel = _path(expected["plan_id"], expected["shot_id"], expected["attempt_id"])
    try:
        raw = storage.bounded(root, rel, 64 << 10)
        record = json.loads(raw)
        if not isinstance(record, dict) or record.get("visual_result") != "pass":
            return None
        # Newly written records are canonical immutable single-link files.
        if record.get("schema_version") == 2 and (p._bytes(record) != raw
                or storage.checked(root, rel).stat().st_nlink != 1):
            return None
        # Existing historical visual review files use either spelling of the still SHA.
        source = record.get("source_sha256", record.get("source_still_sha256"))
        if (source != expected["source_sha256"] or
                any(record.get(k) != v for k, v in expected.items() if k != "source_sha256")
                or not supported_review(record)):
            return None
        return {"path": rel, "sha256": p._sha(raw), "single_link": record.get("schema_version") == 2}
    except (OSError, ValueError):
        return None


def visual_go(root, plan, row, candidate):
    return visual_go_proof(root, plan, row, candidate) is not None


def check_proofs(root, proofs):
    """Keep the exact selected new visual-go evidence stable through publication."""
    for proof in proofs:
        if "adoption" not in proof and ((proof["single_link"] and storage.checked(root, proof["path"]).stat().st_nlink != 1)
                or p._sha(storage.bounded(root, proof["path"], 64 << 10)) != proof["sha256"]):
            raise p.Blocked("正式视频视觉审核证据已变化，停止合成交付")


def record_go(project_dir, sid, aid, *, sha256, notes, independent_notes):
    """Record explicit actual-view observations. Never synthesize an approval."""
    if not _note(notes) or not _note(independent_notes) or notes.strip() == independent_notes.strip():
        raise p.Blocked("需要主审核与独立复审各自的实际观看记录")
    root, project, plan, row, candidate = _approved_video(project_dir, sid, aid)
    if project["production"]["kind"] != "comic":
        raise p.Blocked("此视觉审核门禁适用于漫剧")
    if sha256 != candidate["artifact"]["sha256"]:
        raise p.Blocked("视频摘要与本次实际观看候选不一致")
    attempts = p._receipts(root, plan["plan_id"], sid)
    qc = p._inspect(root, project, row, attempts, candidate)
    if (qc["status"] not in ("pass", "needs_review") or qc["metrics"]["objective_status"] != "pass"
            or any(a["status"] in ("submitted", "unconfirmed") for a in attempts)):
        raise p.Blocked("当前候选技术质检未通过或仍有未解决作业")
    binding = _binding(plan, row, candidate)
    record = {**binding, "schema_version": 2, "visual_result": "pass", "dual_agent_visual": True,
              "visual_notes": notes.strip(), "independent_notes": independent_notes.strip(),
              "basis": "declared-actual-video-observations"}
    rel = _path(binding["plan_id"], sid, aid)

    def guard():
        _, fresh, current, chosen, actual = _approved_video(root, sid, aid)
        if fresh != project or current != plan or chosen != row or actual != candidate:
            raise p.Blocked("审核登记期间候选、计划或审批已变化")
        if p._receipts(root, plan["plan_id"], sid) != attempts:
            raise p.Blocked("审核登记期间镜头作业已变化")

    storage.publish(root, rel, p._bytes(record), guard=guard)
    return {"status": "reviewed", "path": rel, "record_sha256": p._sha(p._bytes(record)),
            "shot_id": sid, "attempt_id": aid, "visual_result": "pass", "automatically_verified": False}
