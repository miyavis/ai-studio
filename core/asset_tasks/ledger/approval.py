"""Freeze readable candidate review and explicit approval/promotion receipts."""
from __future__ import annotations

import base64
import html
import json

from .lifecycle import COLLECTIONS, attempt, base, checkpoint, checked_pins, task_record
from .storage import (bounded, checked, document, encoded, fail, ident, image,
                      publish, root_path, sha)


def _snapshot(receipt):
    return {k:receipt[k] for k in ("schema_version","task","attempt_id","route_id",
                                     "dependency_pins","candidate")}


def _paths(task, approval_id):
    rel = base(task) + "/reviews/" + ident(approval_id, 64, "asset approval_id")
    return (rel+"/review.json", rel+"/index.html", rel+"/approved.json", rel+"/promoted.json")


def _page(snapshot, approval_id, data, mime):
    preview = base64.b64encode(data).decode("ascii")
    details = html.escape(json.dumps(snapshot, ensure_ascii=False, sort_keys=True, indent=2))
    caption = html.escape(snapshot["candidate"]["sha256"])
    return ("<!doctype html><html lang='zh-CN'><meta charset='utf-8'>"
            "<meta http-equiv='Content-Security-Policy' content=\"default-src 'none'; img-src data:\">"
            "<title>素材候选审核</title><h1>素材候选审核（候选尚未获准）</h1>"
            f"<p>审核 ID: <code>{approval_id}</code></p>"
            f"<img src='data:{mime};base64,{preview}' alt='待审核候选'>"
            f"<p>候选 SHA-256: <code>{caption}</code></p>"
            f"<pre>{details}</pre></html>").encode("utf-8")


def _checked_snapshot(root,task,attempt_id,pins,validate_current):
    receipt = attempt(root,task,attempt_id)
    fail(receipt["status"] == "candidate", "only completed asset candidates can be reviewed")
    snapshot = _snapshot(receipt)
    files = [p["path"] for p in snapshot["dependency_pins"].values()]
    files += [snapshot["candidate"]["path"],
              base(task)+"/attempts/"+attempt_id+"/started.json",
              base(task)+"/attempts/"+attempt_id+"/result.json"]
    guard = checkpoint(root,files,validate_current)
    fail(attempt(root,task,attempt_id) == receipt, "asset candidate receipt changed")
    fail(snapshot["dependency_pins"] == checked_pins(root,task,pins),
         "asset candidate dependency pins changed; create a new attempt")
    record,data,mime = image(root,snapshot["candidate"])
    fail(record == snapshot["candidate"], "asset candidate does not match its immutable receipt")
    return snapshot,data,mime,guard


def _manifest(root,task,aid,pins,approval_id=None,validate_current=None):
    snapshot,data,mime,guard = _checked_snapshot(root,task,aid,pins,validate_current)
    matched = sha(encoded(snapshot))
    fail(approval_id is None or approval_id == matched, "asset approval_id does not match the current candidate")
    page = _page(snapshot,matched,data,mime)
    manifest = {"snapshot":snapshot, "approval_id":matched, "page_sha256":sha(page)}
    return manifest,page,_paths(task,matched),guard


def _reviewed(root,manifest,page,paths):
    try:
        record = document(root,paths[0])
        frozen_page = bounded(root,paths[1],len(page))
    except FileNotFoundError as exc:
        raise ValueError("asset review must be generated and inspected before approval") from exc
    fail(record == manifest and frozen_page == page, "asset review record or page changed")


def _approval(manifest):
    return {"decision":"approved", "review_sha256":sha(encoded(manifest)),
            "approval_id":manifest["approval_id"]}


def _approved(root,manifest,paths):
    expected = _approval(manifest)
    try:
        approved = document(root,paths[2])
    except FileNotFoundError as exc:
        raise ValueError("asset candidate has not received explicit approval") from exc
    fail(approved == expected, "asset approval does not match this review")
    return approved


def _entry(task,manifest):
    snapshot = manifest["snapshot"]
    candidate = snapshot["candidate"]
    return {"collection":COLLECTIONS[task["kind"]], "asset_id":task["asset_id"],
            "reference":{"path":candidate["path"],"sha256":candidate["sha256"],"approved":True,
                         **task["variant"], "asset_task":{"task_id":task["task_id"],
                             "fingerprint":task["fingerprint"],"attempt_id":snapshot["attempt_id"],
                             "approval_id":manifest["approval_id"]}}}


def _promotion(task,manifest):
    return {"decision":"promoted", "approval_id":manifest["approval_id"],
            "approval_sha256":sha(encoded(_approval(manifest))), "registry_entry":_entry(task,manifest)}


def _validate_legacy_canvas(root, spec, task, aid, pins):
    """v0.8.0 candidate receipts include actual pixels but not the approved canvas.

    The project supplied by production has a pinned recipe. Re-derive its canvas
    before honoring a historical review/promotion, without resubmitting the job.
    """
    if not spec.get("workflow"):
        return  # standalone ledger has no authored render contract
    receipt = attempt(root,task,aid)
    if receipt["status"] != "candidate" or "canvas" in receipt:
        return
    from ..dag import plan_asset_dag
    from ..gate import load_project
    from ..render import _compile
    _,project,_ = load_project(root)
    dag = plan_asset_dag(project)
    specs = {item["task_id"]:item for item in dag["tasks"]}
    fresh = specs.get(task["task_id"])
    fail(fresh is not None and fresh["fingerprint"] == task["fingerprint"],
         "legacy asset candidate recipe is no longer current")
    plan,_,_,_ = _compile(root, project, {**fresh, "dependency_pins":pins}, specs, dag["max_attempts"])
    fail(receipt["route_id"] == plan["route"]["route_id"]
         and all(receipt["candidate"].get(k) == n for k,n in plan["canvas"].items()),
         "legacy asset candidate route or dimensions differ from approved canvas")


def review_candidate(project_dir, task, attempt_id, *, dependency_pins, validate_current=None):
    root, spec, task = root_path(project_dir), task, task_record(task)
    _validate_legacy_canvas(root,spec,task,attempt_id,dependency_pins)
    manifest,page,paths,guard = _manifest(root,task,attempt_id,dependency_pins,
                                         validate_current=validate_current)
    publish(root,paths[0],encoded(manifest),guard=guard)
    publish(root,paths[1],page,guard=guard)
    return {"status":"needs_review","approval_id":manifest["approval_id"],"review_path":paths[1],
            "candidate":manifest["snapshot"]["candidate"]}


def approve_candidate(project_dir, task, attempt_id, approval_id, *, dependency_pins,
                      validate_current=None):
    root, spec, task = root_path(project_dir), task, task_record(task)
    _validate_legacy_canvas(root,spec,task,attempt_id,dependency_pins)
    ident(approval_id,64,"asset approval_id")
    manifest,page,paths,guard = _manifest(root,task,attempt_id,dependency_pins,approval_id,validate_current)
    try:
        review_versions = checkpoint(root,paths[:2],None)
    except FileNotFoundError as exc:
        raise ValueError("asset review must be generated and inspected before approval") from exc
    _reviewed(root,manifest,page,paths)
    def publish_guard():
        guard()
        review_versions()
    approved = _approval(manifest)
    publish(root,paths[2],encoded(approved),guard=publish_guard)
    return {"status":"approved","approval_id":approval_id,"candidate":manifest["snapshot"]["candidate"]}


def promote_candidate(project_dir, task, attempt_id, approval_id, *, dependency_pins,
                      validate_current=None):
    """Record a promoted registry entry; only visual_assets registration makes it usable."""
    root, spec, task = root_path(project_dir), task, task_record(task)
    _validate_legacy_canvas(root,spec,task,attempt_id,dependency_pins)
    ident(approval_id,64,"asset approval_id")
    manifest,page,paths,guard = _manifest(root,task,attempt_id,dependency_pins,approval_id,validate_current)
    try:
        approval_versions = checkpoint(root,paths[:3],None)
    except FileNotFoundError as exc:
        raise ValueError("asset candidate has no approved review to promote") from exc
    _reviewed(root,manifest,page,paths)
    _approved(root,manifest,paths)
    def publish_guard():
        guard()
        approval_versions()
    promoted = _promotion(task,manifest)
    publish(root,paths[3],encoded(promoted),guard=publish_guard)
    return {"status":"promoted","approval_id":approval_id,"registry_entry":promoted["registry_entry"]}


def verify_promoted(project_dir, task, reference, *, dependency_pins):
    """A reserved-namespace reference is valid only with an exact current record."""
    root, spec, task = root_path(project_dir), task, task_record(task)
    fail(isinstance(reference,dict), "asset registry reference must be an object")
    provenance = reference.get("asset_task")
    fail(isinstance(provenance,dict) and provenance.get("task_id") == task["task_id"]
         and provenance.get("fingerprint") == task["fingerprint"], "stale or missing asset task provenance")
    aid = ident(provenance.get("attempt_id"),32,"asset attempt_id")
    review = ident(provenance.get("approval_id"),64,"asset approval_id")
    _validate_legacy_canvas(root,spec,task,aid,dependency_pins)
    manifest,page,paths,guard = _manifest(root,task,aid,dependency_pins,review)
    try:
        versions = checkpoint(root,paths,None)
        _reviewed(root,manifest,page,paths)
        _approved(root,manifest,paths)
        promoted = document(root,paths[3])
    except FileNotFoundError as exc:
        raise ValueError("asset promotion provenance is missing") from exc
    expected = _promotion(task,manifest)
    fail(encoded(promoted) == encoded(expected)
         and encoded(reference) == encoded(expected["registry_entry"]["reference"]),
         "registered asset does not match its exact approved promotion")
    guard()
    versions()
    return True


def inspect_decisions(root,task,current):
    rows = []
    for receipt in current:
        if receipt["status"] != "candidate":
            continue
        approval_id = sha(encoded(_snapshot(receipt)))
        paths = _paths(task,approval_id)
        if not checked(root,paths[2]).exists():
            # A promotion without an approval is never trustworthy.
            fail(not checked(root,paths[3]).exists(), "asset promotion has no approval")
            continue
        manifest,page,_,guard = _manifest(root,task,receipt["attempt_id"],receipt["dependency_pins"],approval_id)
        _reviewed(root,manifest,page,paths)
        _approved(root,manifest,paths)
        promoted = checked(root,paths[3]).exists()
        if promoted:
            fail(document(root,paths[3]) == _promotion(task,manifest), "asset promotion receipt changed")
        guard()
        rows.append({"attempt_id":receipt["attempt_id"],"approval_id":approval_id,
                     "candidate":receipt["candidate"],"promoted":promoted})
    return rows
