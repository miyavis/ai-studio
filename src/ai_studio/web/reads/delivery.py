"""Bounded, read-only delivery and per-shot evidence for the director viewer."""
from __future__ import annotations

import re
from pathlib import Path

from . import paths

HASH = re.compile(r"[0-9a-f]{64}")
TAKE = re.compile(r"[0-9a-f]{32}")
ERRORS = (OSError, ValueError, RuntimeError, TypeError, KeyError, AttributeError, IndexError, OverflowError)
LOCAL_DELIVERY_DIRS = paths.LOCAL_DELIVERY_DIRS
RECORD_FILES = paths.DELIVERY_RECORD_FILES
MAX_SHOTS = 256
MAX_EXPORTS = 16
MAX_VERIFY_BYTES = 512 << 20
MAX_SIDECAR_BYTES = 8 << 20


class DeliveryLimit(ValueError):
    """A bounded observation cannot verify more evidence in this request."""


def _hash(value):
    return isinstance(value, str) and HASH.fullmatch(value) is not None


def _take(value):
    return isinstance(value, str) and TAKE.fullmatch(value) is not None


def _exact(root, rel, digest, budget):
    if not _hash(digest):
        raise ValueError("invalid evidence digest")
    data, actual = _record(root, rel, budget)
    if actual != digest:
        raise ValueError("evidence changed")
    return data


def _selection_rows(record):
    return [{"shot_id": row["shot_id"], "attempt_id": row["attempt_id"],
             "artifact_sha256": row["artifact"]["sha256"],
             "source_plan_id": (row.get("adoption") or {}).get("source_plan_id", record["production_plan_id"])}
            for row in record["selection"]]


def _reserve(root, rel, budget, *, maximum=MAX_VERIFY_BYTES):
    paths.reject_nested(root, rel)
    _, info = paths.checked(root, rel)
    if not 0 < info.st_size <= min(budget[0], maximum):
        raise DeliveryLimit("delivery verification exceeds read budget")
    budget[0] -= info.st_size
    return info.st_size


def _record(root, rel, budget):
    size = _reserve(root, rel, budget, maximum=paths.JSON_LIMIT)
    return paths.document(root, rel, limit=size)


def _bounded_digest(root, rel, budget, *, maximum=MAX_VERIFY_BYTES):
    # Stream limit uses the observed size, so a replacement after reservation
    # cannot silently increase the amount read. paths.stream pins the inode.
    size = _reserve(root, rel, budget, maximum=maximum)
    return paths.file_digest(root, rel, limit=size)


def _coverage_verified(report, name, count):
    # A numbered legacy assertion can only attest to its actual coverage.
    generic = f"all_{name}_verified"
    numbered = [k for k in report if re.fullmatch(rf"all_[0-9]+_{name}_verified", k)]
    if numbered and numbered != [f"all_{count}_{name}_verified"]:
        return False
    keys = numbered + ([generic] if generic in report else [])
    return (bool(keys) or count == 0) and all(report[key] is True for key in keys)


def _covers(root, folder, video_sha, budget):
    # Optional artwork can change after approval without changing the movie.
    try:
        data, _ = _record(root, f"{folder}/short-covers.json", budget)
        if data["file_sha256"] != video_sha:
            return []
        covers = []
        for name in ("cover-3x4.png", "cover-4x3.png"):
            rel = f"{folder}/{name}"
            digest = _bounded_digest(root, rel, budget, maximum=MAX_SIDECAR_BYTES)
            if data["covers"][name] != digest:
                return []
            covers.append(dict(kind="image", name=name, path=rel, sha256=digest))
        return covers
    except ERRORS:
        return []


def _independent(root, folder, exports, formal, budget, preview_members):
    """Observe a known local manifest/report pair, never follow external paths in reports.

    Verification means bound project-local source evidence and media bytes, not rerunning
    an independent human/Agent QC report or accepting a production approval.
    """
    from ai_studio.core.postprocess.evidence import EXPORTS
    from ai_studio.core.production.pipeline import _bytes, _sha

    try:
        base, _ = paths.checked(root, folder, directory=True)
        paths.reject_nested(root, folder, directory=True)
        files = paths.delivery_members(base, folder)
    except FileNotFoundError:
        return None
    if not {f.name for f in files}.intersection(RECORD_FILES):
        return None
    manifest, md = _record(root, f"{folder}/{RECORD_FILES[0]}", budget)
    report, rd = _record(root, f"{folder}/{RECORD_FILES[1]}", budget)
    if (report.get("manifest_sha256") != md or report.get("final_review") != "GO"
            or report.get("status") != "independent_final_qc_GO_evidence_only_not_release"):
        raise ValueError("independent acceptance record does not bind manifest")
    required = ("audio_exact_packet_equality", "sidecar_byte_equality",
                "all_selected_source_artifact_result_qc_hashes_verified")
    if not all(report.get(key) is True for key in required):
        raise ValueError("independent report lacks recorded verification")
    export_path = paths.relative(manifest["official_export"])
    export_id = Path(export_path).parent.name
    if not _hash(export_id) or export_path != f"{EXPORTS}/{export_id}/export.json":
        raise ValueError("unexpected export evidence path")
    match = next((x for x in exports if x["export_id"] == export_id and x["verified"]), None)
    if not match:
        raise ValueError("formal source export was not verified")
    export = _exact(root, export_path, manifest["official_export_sha256"], budget)
    if (manifest["official_mp4_sha256"] != match["sha256"] or report["baseline_sha256"] != match["sha256"]
            or manifest["timeline_id"] == "" or not _hash(manifest["timeline_id"])):
        raise ValueError("formal source binding changed")
    track = export["soundtrack"]
    audio_path = paths.relative(track["relpath"])
    mode = track.get("mode")
    audio_sha = report.get("approved_audio_sha256")
    if mode == "song" and "approved_song_flac_sha256" in report:
        if audio_sha is not None and audio_sha != report["approved_song_flac_sha256"]:
            raise ValueError("conflicting approved audio hashes")
        audio_sha = report["approved_song_flac_sha256"]
    if (mode not in ("song", "instrumental") or not audio_path.startswith("output/music/")
            or report.get("audio_mode", mode) != mode
            or not _hash(audio_sha)):
        raise ValueError("recorded audio proof does not match frozen export")
    if _bounded_digest(root, audio_path, budget) != track["sha256"]:
        raise ValueError("approved audio bytes changed")
    remix = "remix_approval_sha256" in manifest
    if remix:
        # A post-mix approval applies only to this exact picture lock and final file.
        approval = _exact(root, f"{folder}/remix-approval.json", manifest["remix_approval_sha256"], budget)
        if (mode != "instrumental" or report.get("audio_mode") != mode
                or report.get("video_exact_packet_equality") is not True
                or "approved_song_flac_sha256" in report
                or approval.get("user_decision") != "GO"
                or approval.get("export_id") != export_id
                or approval.get("timeline_id") != manifest["timeline_id"]
                or approval.get("baseline_sha256") != match["sha256"]
                or approval.get("baseline_audio_sha256") != track["sha256"]
                or approval.get("file_sha256") != report["file_sha256"]
                or approval.get("audio_sha256") != audio_sha
                or _bounded_digest(root, f"{folder}/remix.m4a", budget) != audio_sha):
            raise ValueError("instrumental remix approval changed")
    elif track["sha256"] != audio_sha:
        raise ValueError("recorded audio proof does not match frozen export")
    selections, rows = export["selection"], manifest["shots"]
    if not isinstance(rows, list) or not 0 < len(rows) == len(selections) <= MAX_SHOTS:
        raise ValueError("invalid independent shot coverage")
    # All source entries must point at the exact original selected receipt/QC
    # paths and byte-identical artifact; no externally supplied path is followed.
    derivative_count = sum("derivative" in row for row in rows)
    if remix and (derivative_count or manifest["result"]["size"] != match["size"]):
        raise ValueError("remix requires unchanged picture")
    if (len(match["cuts"]) != len(rows)
            or not _coverage_verified(report, "source_order_and_frame_intervals", len(rows))
            or not _coverage_verified(report, "derivative_output_manifest_hashes", derivative_count)
            or not isinstance(report.get("derivatives"), list)
            or len(report["derivatives"]) != derivative_count
            or not isinstance(report.get("shot_sample_compare"), list)
            or [x["shot"] for x in report["shot_sample_compare"]] != [x["shot_id"] for x in selections]):
        raise ValueError("independent report does not cover all selected shots")
    if "all_derivative_output_manifest_hashes_verified" in report:
        # New evidence identifies each derivative by its source shot. Numbered reports predate this contract.
        expected = [row["shot_id"] for row in rows if "derivative" in row]
        observed_ids = [entry.get("shot", entry.get("shot_id")) for entry in report["derivatives"]]
        if (any(type(sid) is not int for sid in observed_ids) or sorted(observed_ids) != sorted(expected)
                or any(not isinstance(row["derivative"], dict) or not row["derivative"]
                       for row in rows if "derivative" in row)):
            raise ValueError("independent derivative coverage changed")
    cursor = 0
    for row, selected, cut in zip(rows, selections, match["cuts"]):
        sid, take = selected["shot_id"], selected["attempt_id"]
        plan = (selected.get("adoption") or {}).get("source_plan_id", match["plan_id"])
        if (type(sid) is not int or sid <= 0 or not _take(take) or not _hash(plan)
                or cut["shot_id"] != sid or row["shot_id"] != sid or row["selection"] != selected
                or row["start_frame"] != cursor or row["start_frame"] != cut["start_frame"]
                or row["end_frame"] != cut["end_frame"] or row["end_frame"] <= cursor):
            raise ValueError("shot selection or frame interval changed")
        cursor = row["end_frame"]
        artifact = selected["artifact"]
        receipt_path = f"output/production/attempts/{plan}/{sid}/{take}/result.json"
        qc_path = f"output/production/video_visual_qc/{plan}/{sid:02d}-{take}.json"
        source, qc = row["source_result"], row["source_review"]
        if (source["path"] != receipt_path or qc["qc_path"] != qc_path
                or qc["conclusion"] != "GO" or qc["source_attempt_id"] != take
                or qc["source_sha256"] != artifact["sha256"]):
            raise ValueError("source proof is not the selected attempt")
        result = _exact(root, receipt_path, source["sha256"], budget)
        receipt = result["receipt"]
        if (result["sha256"] != _sha(_bytes(receipt)) or receipt["plan_id"] != plan
                or receipt["shot_id"] != sid or receipt["attempt_id"] != take
                or receipt["status"] != "rendered" or receipt["artifact"] != artifact
                or not _take(receipt["render_id"])):
            raise ValueError("source receipt binding changed")
        if artifact["path"] != f"output/production/candidates/{sid}/{receipt['render_id']}/candidate.mp4":
            raise ValueError("source artifact path is not the original candidate")
        if _bounded_digest(root, artifact["path"], budget) != artifact["sha256"]:
            raise ValueError("source candidate bytes changed")
        observed = _exact(root, qc_path, qc["qc_sha256"], budget)
        if (observed.get("plan_id") != plan or observed.get("shot_id") != sid
                or observed.get("attempt_id") != take or observed.get("artifact") != artifact
                or observed.get("visual_result") != "pass"):
            raise ValueError("source QC binding changed")
    final = manifest["result"]
    if (cursor != match["frames"] or final["frames"] != cursor or final["fps"] != match["fps"]
            or len(match["cuts"]) != len(rows) or report["file_sha256"] != final["output_sha256"]
            or not _hash(final["output_sha256"]) or report["video"]["nb_read_frames"] != str(cursor)
            or [report["video"]["width"], report["video"]["height"]] != final["size"]):
        raise ValueError("final delivery record does not match frame coverage")
    # Exact digest match, not a guessed final filename. Bounded to a recognized local directory.
    if folder != "output/delivery":
        preview_members = {}
    videos = [f for f in files if f.suffix.casefold() == ".mp4"]
    primary = [f for f in videos if not paths.is_short_preview_media(f"{folder}/{f.name}")]
    if len(primary) > 4:
        raise ValueError("ambiguous local final media")
    found = []
    for f in primary:
        rel = f"{folder}/{f.name}"
        if _bounded_digest(root, rel, budget) == final["output_sha256"]:
            found.append(rel)
    # Preview clips never consume primary slots. Unverified copies can still
    # make the final ambiguous, and a legacy final may itself use this prefix.
    primary_size = paths.checked(root, found[0])[1].st_size if found else None
    for f in videos:
        rel = f"{folder}/{f.name}"
        if f in primary or (primary_size is not None and rel in preview_members):
            continue
        if primary_size is not None and paths.checked(root, rel)[1].st_size != primary_size:
            continue
        if _bounded_digest(root, rel, budget) == final["output_sha256"]:
            found.append(rel)
    if len(found) != 1:
        raise ValueError("independent final media missing, ambiguous or changed")
    if not isinstance(manifest["sidecars"], dict) or manifest["sidecars"] != report["sidecars"] or len(manifest["sidecars"]) > 8:
        raise ValueError("sidecar evidence mismatch")
    sidecars = []
    for name, digest in sorted(manifest["sidecars"].items()):
        if paths.relative(name) != name or "/" in name or Path(name).suffix.lower() not in {".srt", ".lrc", ".txt"}:
            raise ValueError("invalid sidecar path")
        rel = f"{folder}/{name}"
        if _bounded_digest(root, rel, budget, maximum=MAX_SIDECAR_BYTES) != digest:
            raise ValueError("sidecar changed")
        sidecars.append({"path": rel, "sha256": digest})
    # External independent supplements and temporary review image paths are
    # not accessed. They are historical report assertions, not local authorization.
    if _record(root, f"{folder}/{RECORD_FILES[0]}", budget)[1] != md or _record(root, f"{folder}/{RECORD_FILES[1]}", budget)[1] != rd:
        raise ValueError("independent records changed during observation")
    return {"path": found[0], "sha256": final["output_sha256"], "frames": cursor,
            "covers": _covers(root, folder, final["output_sha256"], budget),
            **({"remix_audio": dict(kind="audio", path=f"{folder}/remix.m4a", sha256=audio_sha)} if remix else {}),
            "fps": final["fps"], "size": final["size"], "verified": True,
            "visual_qc_go": True, "plan_id": match["plan_id"], "current_plan": match["current_plan"],
            **({"current_soundtrack": match["current_soundtrack"]} if "current_soundtrack" in match else {}),
            "export_id": export_id, "timeline_id": manifest["timeline_id"], "sidecars": sidecars, "report_sha256": rd,
            "verification": "independent_record_and_local_sources_verified",
            "note": "独立验收报告记录 GO；已核对工程内凭据和媒体，未重新运行报告中的外部实验或视觉验收，不是原生批准。"}


def _current_comic_soundtrack(project, music, soundtrack):
    """Use already validated snapshot evidence; return (verified, exact binding).

    A visual plan is independent of an instrumental selection or Cue mix.
    Neither a missing required audio approval nor a bad ledger means silence.
    """
    from ai_studio.core.soundtrack import enabled
    try:
        if enabled(project):
            timeline = soundtrack["timeline"]
            mix = timeline.get("mix")
            if (timeline["status"] != "mixed" or not isinstance(mix, dict)
                    or timeline["plan_id"] != mix["plan_id"]
                    or timeline["approval_id"] != mix["approval_id"]):
                return False, None
            return True, {"kind": "approved-soundtrack-mix", **{k: mix[k] for k in
                ("plan_id", "path", "sha256", "duration_seconds", "approval_id")}}
        if music.get("reason") or music.get("status") not in {"ready", "approved"}:
            return False, None
        track = music.get("selected")
        if track is None:
            return (not project.get("music") and not music.get("active_approval_id")), None
        if (music["status"] != "approved" or track.get("mode") != "instrumental"
                or track.get("approval_id") != music.get("active_approval_id")):
            return False, None
        return True, track
    except ERRORS:
        return False, None


def delivery_view(root, formal, postprocess, *, project=None, music=None, soundtrack=None, music_timeline=None, editorial_observed=True):
    """Verify existing historical native exports separately from current picture and audio."""

    from ai_studio.core.postprocess.evidence import EXPORTS, export_record

    production = project.get("production") if isinstance(project, dict) else None
    comic = isinstance(production, dict) and production.get("kind") == "comic"
    approved_audio, audio_binding = (_current_comic_soundtrack(project, music or {}, soundtrack or {})
                                     if comic else (False, None))
    if not comic and music and music_timeline:
        timeline = music_timeline.get("timeline") or {}
        audio_binding = timeline.get("audio")
        approved_audio = (music.get("status") == music_timeline.get("status") == "approved"
                          and isinstance(audio_binding, dict) and audio_binding == music.get("selected")
                          and _hash(audio_binding.get("sha256")))
    rows = []
    access_denied = False
    from ai_studio.core.production import editorial_mix
    budget = [MAX_VERIFY_BYTES]
    editorial_budget = [editorial_mix.VIEW_BUDGET]
    for row in postprocess.get("exports", [])[:MAX_EXPORTS]:
        eid = row.get("export_id")
        if not _hash(eid):
            continue
        item = {"export_id": eid, "path": row.get("source"), "sha256": row.get("source_sha256"),
                "verified": False, "current_plan": False, "visual_qc_go": False,
                "verification": "recorded_manifest_only"}
        item["current_soundtrack"] = False
        try:
            record, digest = _record(root, f"{EXPORTS}/{eid}/export.json", budget)
            source = paths.relative(record["destination"])
            if len(source.split("/")) != 2 or not source.startswith("output/") or Path(source).suffix.casefold() != ".mp4":
                raise ValueError("unexpected formal export path")
            _reserve(root, source, budget)
            context = {}
            def reserve(rel, size):
                if _reserve(root, rel, editorial_budget, maximum=size) != size:
                    raise DeliveryLimit("editorial mix evidence changed size")
            if isinstance(record.get("soundtrack"), dict) and record["soundtrack"].get("kind") == editorial_mix.KIND:
                proof = export_record(root, eid, editorial_context=context, reserve=reserve)
            else:
                proof = export_record(root, eid)
            if _record(root, f"{EXPORTS}/{eid}/export.json", budget)[1] != digest:
                raise ValueError("formal export record changed")
            if proof["relpath"] != source or proof["sha256"] != record["sha256"]:
                raise ValueError("formal export media binding changed")
            item.update(path=proof["relpath"], sha256=proof["sha256"], plan_id=proof["production_plan_id"],
                        current_plan=proof["production_plan_id"] == formal.get("plan_id"),
                        frames=proof["frames"], fps=proof["fps"], size=proof["size"], cuts=proof["cuts"],
                        selection=_selection_rows(record), selected_shot_ids=[x["shot_id"] for x in record["selection"]],
                        verified=True, verification="director_export_record_and_media_verified")
            item["current_soundtrack"] = (approved_audio and "soundtrack" in record
                                          and record["soundtrack"] == audio_binding)
            bound = record.get("soundtrack")
            if comic and approved_audio and item["current_plan"] and isinstance(bound, dict):
                from ai_studio.core.soundtrack import enabled
                if editorial_observed and bound.get("kind") == editorial_mix.KIND and not enabled(project):
                    plan = context["plan"]
                    try:
                        current = editorial_mix.require(root, plan, record["selection"], record["visual_review_proofs"],
                                                        bound["mix_id"], audio_binding, reserve=reserve,
                                                        media_digest=lambda rel,size: paths.file_digest(root,rel,limit=size))
                    except DeliveryLimit:
                        raise
                    except ERRORS:
                        current = None  # Valid historical picture; current mix files/approval are not verified.
                    item["current_soundtrack"] = current == bound
        except DeliveryLimit:
            item["verification"] = "verification_budget_exceeded"
        except PermissionError:
            item["verification"] = "permission_denied"
            access_denied = True
        except ERRORS:
            item["verification"] = "recorded_export_unverified"
        rows.append(item)
    from .short_preview import preview_view
    preview, preview_status = preview_view(root)
    # Exclude only actual media verified for the bound preview, never a mere
    # caller-authored path/digest assertion in an invalid manifest.
    preview_members = ({row["path"]:row["sha256"] for row in
                        [preview["video"], *(shot["video"] for shot in preview["shots"])]}
                       if preview_status == "verified" else {})
    independent, issue, limit_reason = [], False, None
    for folder in LOCAL_DELIVERY_DIRS:
        try:
            item = _independent(root, folder, rows, formal, budget, preview_members)
            if item is not None:
                # Keep older cuts available without treating a different approved timeline as current.
                if not comic and music_timeline:
                    timeline_id = (music_timeline.get("timeline") or {}).get("timeline_id")
                    if timeline_id is not None and item["timeline_id"] != timeline_id:
                        item["current_plan"] = False
                independent.append(item)
        except paths.DeliveryEntriesLimit as exc:
            issue, limit_reason = True, str(exc)
        except DeliveryLimit:
            issue, limit_reason = True, "独立交付证据超出单文件或总读取预算"
        except PermissionError:
            access_denied = issue = True
        except ERRORS:
            issue = True
    verified = any(row["verified"] for row in rows)
    return {"preview": preview, "preview_status": preview_status, "status": "verified" if verified else "blocked" if rows or issue or postprocess.get("status") == "blocked" else "none",
            "formal_exports": rows, "independent": independent,
            "exports_truncated": len(postprocess.get("exports", [])) > MAX_EXPORTS,
            "independent_status": "verified" if independent else "blocked" if issue else "none",
            "reason": "交付文件读取权限不足，请先恢复访问权限，无需重新生成。" if access_denied and not verified
            else (limit_reason or "独立交付证据不完整或发生变化") if issue else None}


def permit_independent_media(root, rel, expected_sha256):
    """Revalidate the entire local proof on every media request, never trust a declaration."""
    from ai_studio.core.postprocess import status

    rel = paths.relative(rel)
    if (not paths.is_local_delivery_path(rel) or len(rel.split("/")) != 3
            or (Path(rel).suffix.lower() != ".mp4" and Path(rel).name not in paths.FINAL_ATTACHMENTS)
            or not _hash(expected_sha256)):
        raise paths.ReadBoundary("独立成片预览需要实际证据及匹配 SHA-256")
    try:
        result = delivery_view(root, {}, status(root))
    except ERRORS as exc:
        raise paths.ReadBoundary("独立交付证据不可核验") from exc
    if not any(row["verified"] and item and item["path"] == rel and item["sha256"] == expected_sha256
               for row in result["independent"] for item in (row, *row["covers"], row.get("remix_audio"))):
        raise paths.ReadBoundary("独立成片或验收证据已失效")
    return rel


def _qc(root, row, plan_id, card, rows=None, source_rows=None):
    """Project native visual proof only for the exact approved plan and receipt."""
    from ai_studio.core.production.visual_review import _binding, distinct_notes, handoff_valid, review_state
    sid, take = row.get("shot_id"), row.get("attempt_id")
    adoption = row.get("adoption")
    source = adoption.get("source_plan_id") if isinstance(adoption, dict) else plan_id
    pin = row.get("qc_record_sha256")
    if not _take(take) or not _hash(source) or (adoption is not None and not isinstance(adoption, dict)):
        return {}, source, "mismatch"
    if row.get("stage") == "image":
        return {}, source, "unknown"
    try:
        route = card["visual_review_route"]
        if route["route_id"] != row.get("route_id") or not route.get("director_source"):
            return {}, source, "mismatch"
        expected = _binding({"plan_id": source}, {"shot_id": sid, "route": route},
                            {"attempt_id": take, "job_id": row.get("job_id"), "artifact":
                             {"kind": "video", "path": row.get("path"), "sha256": row.get("sha256")},
                             **({"layer": row["layer"]} if "layer" in row else {})})
        rel = f"output/production/video_visual_qc/{source}/{sid:02d}-{take}.json"
        q, digest = paths.document(root, rel, limit=64<<10)
        if ((adoption is not None and not _hash(pin)) or (pin is not None and pin != digest)):
            return {}, source, "mismatch"
        state = review_state(q, expected, digest=digest, single_link=paths.checked(root, rel)[1].st_nlink == 1,
                             handoff_rows=rows)
        if adoption is not None and state == "pass" and "observed_exit" in q:
            from ai_studio.core.production.director_phase import _approved_review
            if source not in source_rows:
                try:
                    source_rows[source] = _approved_review(root, source)["shots"]
                except ERRORS:
                    source_rows[source] = None
            if not handoff_valid(q, sid, source_rows[source]):
                state = "needs_review"
        return ({} if state == "mismatch" else q), source, state
    except FileNotFoundError:
        if adoption is not None and pin is None and distinct_notes(row.get("qc_approval_notes")):
            return {"visual_notes": "\n".join(row["qc_approval_notes"])}, source, "pass"
        return {}, source, "missing"
    except ERRORS:
        return {}, source, "mismatch"


def progress_view(root, formal, candidates, shots, director, delivery):
    plan_id = formal.get("plan_id")
    phase = director.get("phase") if isinstance(director, dict) else None
    ids = {x["shot_id"] for x in shots if type(x.get("shot_id")) is int and x["shot_id"] > 0}
    jobs = [{"shot_id": x.get("shot_id"), "attempt_id": x.get("attempt_id"), "job_id": x.get("job_id"),
             "plan_id": x.get("plan_id"), "state": x.get("status"), "status": x.get("status"),
             "current_plan": x.get("current_plan") is True, "recoverable": x.get("recoverable") is True}
            for x in formal.get("unresolved_attempts", []) if x.get("shot_id") in ids]
    names = ("candidate_shots", "selected_shots", "pending_shots", "failed_shots",
             "inflight_shots", "review_required_shots", "go_shots", "needs_repair_shots", "postproduction_required_shots")
    result = {"stage": phase, "plan_id": plan_id, "total": len(ids), "shots": [],
              **dict.fromkeys(names, None)}
    if formal.get("status") == "blocked" or formal.get("history_status"):
        return {**result, "proof_status":"blocked"}, jobs
    if not _hash(plan_id) or formal.get("approval_status") != "approved":
        return {**result, "proof_status":"unknown"}, jobs
    kind = "video" if phase == "video" else "image" if phase == "stills" else None
    if not kind:
        return {**result, "proof_status":"unknown"}, jobs
    exports = [x for x in delivery["formal_exports"] if x.get("verified") and x.get("plan_id")==plan_id]
    maps = [{x["shot_id"]:(x["attempt_id"],x["artifact_sha256"],x["source_plan_id"])
             for x in export.get("selection",[])} for export in exports]
    ambiguous = bool(maps and any(x != maps[0] for x in maps[1:]))
    choices = maps[0] if maps and not ambiguous else {}
    result["selection_status"] = "multiple_exports" if ambiguous else "verified" if maps else "not_recorded"
    selected, current = set(), {}
    rows = formal.get("evidence", {}).get("facts", {}).get("shots")
    source_rows = {}
    cards = {x["shot_id"]: x for x in formal.get("shots", []) if x.get("shot_id") in ids}
    latest = {sid: x["latest_attempt"] for sid, x in cards.items() if "latest_attempt" in x}
    receipts = {sid: x for sid, x in latest.items() if isinstance(x, dict)
                and _take(x.get("attempt_id")) and x.get("plan_id", plan_id) == plan_id}
    for row in candidates:
        sid = row.get("shot_id")
        if (row.get("type") != "production" or row.get("stage") != kind or row.get("plan_id") != plan_id
                or row.get("status") != "needs_human_qc" or sid not in ids or not _hash(row.get("sha256"))):
            continue
        q, source, state = _qc(root, row, plan_id, cards.get(sid, {}), rows, source_rows)
        choice = choices.get(sid) == (row.get("attempt_id"),row["sha256"],source)
        if choice:
            selected.add(sid)
        # Count the selected take, otherwise the current one. An older GO
        # must never clear a new take that has no matching review.
        receipt = receipts.get(sid, {})
        legacy_take = cards.get(sid, {}).get("attempt_id")
        is_latest = (receipt.get("status") == "rendered" and receipt["attempt_id"] == row.get("attempt_id")
                     if sid in latest else not legacy_take or legacy_take == row.get("attempt_id"))
        if cards.get(sid, {}).get("layer") is not None:
            is_latest = legacy_take == row.get("attempt_id") and cards[sid]["layer"] == row.get("layer")
        layer_invalid = cards.get(sid, {}).get("layer_status") == "invalid_or_unchecked"
        is_current = choice or (sid not in choices and is_latest and not layer_invalid)
        if is_current:
            current[sid] = state
        notes = q.get("visual_notes") or q.get("actual_observation")
        approved_notes = row.get("qc_approval_notes")
        if (not notes and isinstance(row.get("adoption"), dict) and _hash(source)
                and row.get("qc_record_sha256") is None and isinstance(approved_notes, list)
                and approved_notes and all(isinstance(note, str) for note in approved_notes)):
            notes = "\n".join(approved_notes)
        result["shots"].append({"shot_id":sid,"attempt_id":row.get("attempt_id"),"artifact_sha256":row["sha256"],
                                "source_plan_id":source,"qc_status":state,"selected":choice,"current":is_current,
                                **({"layer": row["layer"]} if "layer" in row else {}),
                                "postproduction_required":q.get("postproduction_required"),
                                "visual_notes":notes if isinstance(notes,str) else None})
        if is_current and not ambiguous and state == "pass" and "observed_exit" in q:
            from ai_studio.core.production.visual_review import supported_review
            if supported_review(q):
                result["shots"][-1]["observed_exit"] = q["observed_exit"]
    for sid, card in cards.items():
        if card.get("layer_status") == "invalid_or_unchecked" and sid not in current:
            current[sid] = "mismatch"
    go = {sid for sid, state in current.items() if state == "pass"}
    fail = {sid for sid, state in current.items() if state == "fail"}
    post = {sid for sid, state in current.items() if state == "postproduction_required"}
    # Production status follows the most recent receipt, independently of an
    # already published selection. Keep unrelated unfinished jobs in the job list.
    inflight = {j["shot_id"] for j in jobs if j["current_plan"] and (
        j["shot_id"] not in latest or (j["shot_id"] in receipts
        and receipts[j["shot_id"]]["attempt_id"] == j["attempt_id"]
        and receipts[j["shot_id"]].get("status") == j["status"]))}
    failed = {sid for sid, receipt in receipts.items() if receipt.get("status") == "failed"}
    have = set(current)
    result.update(proof_status="verified", candidate_shots=len(have),selected_shots=None if ambiguous else len(selected),
                  inflight_shots=len(inflight), failed_shots=len(failed),
                  pending_shots=len(ids-have-inflight-failed),review_required_shots=len(have-go-fail-post),
                  postproduction_required_shots=len(post),
                  go_shots=len(go),needs_repair_shots=len(fail))
    return result,jobs
