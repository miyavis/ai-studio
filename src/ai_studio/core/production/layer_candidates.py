"""Separate immutable registry for local, losslessly derived current-plan takes."""
from fractions import Fraction
from itertools import islice
import json
from pathlib import Path
import shutil
import tempfile
import time

from ai_studio.core.asset_tasks.ledger import storage
from . import mouth_repair as rgb, pipeline as p
from .video_commands import _approved_video

_PREFIX_MODES = {"pika-dialogue-take", "h3-director-i2v"}
_RECORD_LIMIT = 64 << 10
_MAX_TAKES = 32


def output_base(sid, layer_id):
    return f"output/production/layers/{p._shot_id(sid)}/{p._id(layer_id, 64, 'layer_id')}"


def _directory(plan, sid):
    return f"output/production/layer_candidates/{p._id(plan['plan_id'], 64, 'plan_id')}/{p._shot_id(sid)}"


def _document(root, rel):
    raw = storage.bounded(root, rel, _RECORD_LIMIT)
    if storage.checked(root, rel).stat().st_nlink != 1:
        raise p.Blocked("分层凭据必须是独立文件")
    return raw


def _approval_sha(root, pid):
    return p._sha(_document(root, f"output/production/reviews/{pid}/approval.json"))


def apply_receipt(root, recipe, artifact, decoded, parent, *, preview=None):
    return {"schema_version": 1, "recipe": recipe, "artifact": artifact, "decoded_rgb_sha256": decoded,
            **({"preview": preview} if preview is not None else {}),
            "approval_sha256": _approval_sha(root, parent["plan_id"]), "parent_sha256": p._sha(p._bytes(parent))}


def _pin(root, record):
    path, pin = rgb._pinned(root, record, approval=False)
    if path.stat().st_nlink != 1:
        raise p.Blocked("分层素材必须为独立文件")
    return path, pin


def _retained(plan, row):
    route = row["route"]
    timing = route["timing"]
    if (plan.get("director_phase") != "video" or route.get("media_type") != "video"
            or not route.get("director_source") or route.get("render_mode") not in _PREFIX_MODES
            or str(row["shot_id"]) in plan.get("video_carry_forward", {})
            or not 0 < timing["frames"] <= route["render_frames"]):
        raise p.Blocked("当前分层晋升仅支持按前缀剪切的本计划原生正式视频")
    return [0, timing["frames"]]


def _apply(root, plan, row, attempts, parent_id, layer_id, *, pin=_pin):
    sid, route, pid = row["shot_id"], row["route"], plan["plan_id"]
    retained = _retained(plan, row)
    parent = next((a for a in attempts if a["attempt_id"] == parent_id and a["status"] == "rendered"
                   and a["plan_id"] == pid and a["shot_id"] == sid and a["route_id"] == route["route_id"]), None)
    if parent is None or any(a["status"] in {"submitted", "unconfirmed"} for a in attempts):
        raise p.Blocked("原生分层底片缺失、计划已变化或仍有未解决的原作业")
    base = output_base(sid, layer_id)
    raw = _document(root, f"{base}/apply.json")
    receipt = json.loads(raw)
    recipe, artifact = receipt["recipe"], receipt["artifact"]
    decoded = p._id(receipt["decoded_rgb_sha256"], 64, "decoded RGB SHA-256")
    source = recipe["source"]
    start, end = recipe["start_frame"], recipe["end_frame"]
    preview = receipt.get("preview")
    if preview is not None and preview != {"path": f"{base}/preview.mp4", "kind": "video",
                                           "sha256": p._id(preview["sha256"], 64, "preview SHA-256")}:
        raise p.Blocked("分层预览凭据无效")
    if (p._bytes(receipt) != raw or receipt != apply_receipt(root, recipe, artifact, decoded, parent, preview=preview)
            or p._sha(p._bytes(recipe)) != layer_id or recipe.get("schema_version") != 1
            or recipe.get("kind") != "fixed-matte" or artifact !=
            {"path": f"{base}/candidate.mkv", "sha256": artifact.get("sha256"), "kind": "video"}
            or type(start) is not int or type(end) is not int or not 0 <= start < end <= retained[1]
            or source["frames"] != route["render_frames"]
            or Fraction(source["fps"]) != Fraction(route["timing"]["fps"])):
        raise p.Blocked("分层合成凭据、当前计划或剪辑区间不一致")
    original, source_pin = pin(root, parent["artifact"])
    expected_parent = {k: parent[k] for k in ("plan_id", "route_id", "attempt_id", "render_id", "shot_id")}
    if recipe["candidate"] != expected_parent | source_pin:
        raise p.Blocked("分层底片与原生渲染凭据不一致")
    overlay, overlay_pin = pin(root, recipe["overlay"])
    mask, mask_pin = pin(root, recipe["mask"])
    result, result_pin = pin(root, artifact)
    if (recipe["overlay"] != overlay_pin or recipe["mask"] != mask_pin
            or len({original, overlay, mask, result}) != 4 or overlay_pin["sha256"] == source_pin["sha256"]
            or result_pin["sha256"] == source_pin["sha256"]):
        raise p.Blocked("分层素材路径或 SHA-256 不一致")
    return {"schema_version": 1, "kind": "fixed-matte", "layer_id": layer_id, "plan_id": pid,
            "shot_id": sid, "route_id": route["route_id"], "parent_attempt_id": parent_id,
            "apply_sha256": p._sha(raw), "retained_frames": retained, "artifact": artifact,
            **({"preview": preview} if preview else {})}, receipt


def _selection_id(proof):
    return p._sha(p._bytes(proof))[:32]


def get(root, plan, row, attempts, aid, *, observe=None, only_layer=None):
    """Read exactly one selection; never interpret a derived ID as a remote job."""
    rel = f"{_directory(plan, row['shot_id'])}/{p._id(aid, 32, 'attempt_id')}.json"
    if not storage.checked(root, rel).exists():
        return None
    try:
        raw = _document(root, rel)
        proof = json.loads(raw)
        if proof.get("kind") == "editorial-replacement":
            from .editorial_candidates import read
            return read(root, plan, row, attempts, aid, raw, proof, observe=observe, only_layer=only_layer)
        parent_id = p._id(proof["parent_attempt_id"], 32, "original attempt_id")
        if only_layer is not None and proof["layer_id"] != only_layer:
            return None
        versions = proof.get("file_versions", {})
        if not isinstance(versions, dict) or len(versions) > 4:
            raise p.Blocked("分层文件版本记录无效")
        def pin(base, record):
            if observe is None:
                return _pin(base, record)
            return observe(base, record, versions.get(record["path"]))
        expected, _ = _apply(root, plan, row, attempts, parent_id, proof["layer_id"], pin=pin)
        registered = proof["registered_ns"]
        metadata = {"registered_ns": registered}
        if versions:
            metadata["file_versions"] = versions
        if (type(registered) is not int or not 0 < registered < 2**63
                or raw != p._bytes(expected | metadata) or aid != _selection_id(expected)
                or any(aid == a["attempt_id"] for a in attempts)):
            raise p.Blocked("正式分层登记凭据已变化或候选 ID 冲突")
        return {"attempt_id": aid, "artifact": expected["artifact"], "status": "rendered",
                "plan_id": expected["plan_id"], "shot_id": expected["shot_id"],
                "route_id": expected["route_id"], "layer": proof}
    except PermissionError as exc:
        raise p.Blocked("分层文件权限不足，请先恢复项目访问权限，不要重新生成视频") from exc
    except (OSError, ValueError, TypeError, KeyError, AttributeError, ArithmeticError) as exc:
        raise p.Blocked(f"正式分层候选证据无效：{exc}") from exc


def _records(root, plan, row):
    folder = storage.directory(root, _directory(plan, row["shot_id"]))
    if not folder.exists():
        return []
    entries = list(islice(folder.iterdir(), _MAX_TAKES + 2))
    records = [f for f in entries if not f.name.startswith(".asset-")]
    if len(entries) >= _MAX_TAKES + 2:
        raise p.Blocked("分层登记目录超过观察上限")
    if len(records) > _MAX_TAKES:
        raise p.Blocked("本镜正式分层登记超过上限")
    return sorted(records)


def for_shot(root, plan, row, attempts, *, invalid=None, observe=None, only_layer=None):
    """Isolate broken history during enumeration. Explicit selections still use strict get()."""
    if plan.get("director_phase") != "video":
        return []
    takes = []
    for path in _records(root, plan, row):
        try:
            if path.suffix != ".json":
                raise p.Blocked("无效的分层登记目录项")
            take = get(root, plan, row, attempts, path.stem, observe=observe, only_layer=only_layer)
            if take is not None:
                takes.append(take)
            elif only_layer is None:
                raise p.Blocked("分层候选在观察期间改变")
        except (ValueError, OSError) as exc:
            if invalid is not None:
                issue = {"attempt_id": path.stem, "reason": str(exc)}
                try:
                    raw = _document(root, path.relative_to(root).as_posix())
                    proof = json.loads(raw)
                    if raw != p._bytes(proof):
                        raise ValueError("noncanonical layer record")
                    stamp = proof.pop("registered_ns")
                    proof.pop("file_versions", None)
                    if (_selection_id(proof) == path.stem and type(stamp) is int and 0 < stamp < 2**63
                            and proof["plan_id"] == plan["plan_id"] and proof["shot_id"] == row["shot_id"]
                            and proof["route_id"] == row["route"]["route_id"]):
                        issue.update(parent_attempt_id=proof["parent_attempt_id"], registered_ns=stamp)
                except (ValueError, OSError, KeyError, TypeError, AttributeError):
                    pass
                invalid.append(issue)
    return sorted(takes, key=lambda take: (take["layer"]["registered_ns"], take["attempt_id"]))


def current_layer(attempts, derived, invalid=()):
    """A newer native take supersedes the automatic default, not older options."""
    if attempts and attempts[-1]["status"] == "rendered":
        aid = attempts[-1]["attempt_id"]
        best = next((take for take in reversed(derived) if take["layer"]["parent_attempt_id"] == aid), None)
        for issue in invalid:
            if issue.get("parent_attempt_id", aid) == aid and (not best or
                    (issue.get("registered_ns", 2**63), issue["attempt_id"]) >=
                    (best["layer"]["registered_ns"], best["attempt_id"])):
                raise p.Blocked("当前分层候选失效，请显式选择有效版本")
        return best
    return None


def check_selected(root, plan, takes):
    rows = {r["shot_id"]: r for r in plan["shots"]}
    for item in takes:
        if "layer" not in item:
            continue
        sid = item["shot_id"]
        attempts = p._receipts(root, plan["plan_id"], sid)
        take = get(root, plan, rows[sid], attempts, item["attempt_id"])
        if take is None or any(item[k] != take[k] for k in ("artifact", "layer")):
            raise p.Blocked("分层候选凭据在观察或交付期间已改变")


def _verify_pixels(root, applied):
    from .layers import _mask

    recipe = applied["recipe"]
    pins = [recipe[k] for k in ("candidate", "overlay", "mask")] + [applied["artifact"]]
    paths = [storage.checked(root, pin["path"]) for pin in pins]
    source = rgb._probe(paths[0])
    width, height, frames, _ = rgb._alignment(source)
    if source != recipe["source"]:
        raise p.Blocked("分层底片的实际视频规格与合成凭据不一致")
    if shutil.disk_usage(root).free < width * height * frames * 6 + sum(p.stat().st_size for p in paths) + (64 << 20):
        raise p.Blocked("分层像素复核暂存空间不足")
    with tempfile.TemporaryDirectory(dir=root, prefix=".layer-verify-") as tmp:
        work = Path(tmp)
        copies = [work / f"{i}{path.suffix.lower()}" for i, path in enumerate(paths)]
        for path, dst, pin in zip(paths, copies, pins):
            rgb._snapshot(path, dst, pin)
        info = rgb._probe(copies[3], silent=True)
        if (info["codec"] != "ffv1" or rgb._alignment(info) != rgb._alignment(source)
                or rgb._alignment(rgb._probe(copies[1], silent=True)) != rgb._alignment(source)):
            raise p.Blocked("底片、图层及分层输出的实际帧序或媒体格式不匹配")
        expected = rgb.composite_pixels(work, recipe, copies[:3], _mask)
        decoded = rgb._run([*rgb._decode_args(copies[3], frames), "-f", "hash", "-hash", "sha256", "pipe:1"],
                           timeout=120)
        if expected != applied["decoded_rgb_sha256"] or decoded.strip() != f"SHA256={expected}".encode():
            raise p.Blocked("独立像素复算与分层输出或凭据不一致")


def promote(project_dir, sid, parent_id, layer_id, sha256):
    """Register an exact verified layer output as a candidate, not a visual GO."""
    p._id(sha256, 64, "layer artifact SHA-256")
    p._id(layer_id, 64, "layer_id")
    root, project, plan, row, parent = _approved_video(project_dir, sid, parent_id)
    if project["production"]["kind"] != "comic":
        raise p.Blocked("仅支持漫剧正式分层候选")
    attempts = p._receipts(root, plan["plan_id"], sid)
    proof, applied = _apply(root, plan, row, attempts, parent_id, layer_id)
    if sha256 != proof["artifact"]["sha256"]:
        raise p.Blocked("分层候选与指定 SHA-256 不一致")
    aid = _selection_id(proof)
    if any(aid == a["attempt_id"] for a in attempts):
        raise p.Blocked("分层候选 ID 与原生尝试冲突")
    rel = f"{_directory(plan, sid)}/{aid}.json"
    existing = get(root, plan, row, attempts, aid)
    if existing is None:
        inputs = [applied["recipe"][key] for key in ("candidate", "overlay", "mask")] + [proof["artifact"]]
        versions = {item["path"]: list(storage.version(root, item["path"])) for item in inputs}
        registration = proof | {"registered_ns": time.time_ns(), "file_versions": versions}
        try:
            if "preview" in proof:
                _pin(root, proof["preview"])
            _verify_pixels(root, applied)
        except p.Blocked:
            raise
        except rgb._ERRORS as exc:
            raise p.Blocked("无法复核分层合成的实际像素") from exc
    else:
        registration = existing["layer"]

    def guard():
        _, fresh, current, target, original = _approved_video(root, sid, parent_id)
        now = p._receipts(root, plan["plan_id"], sid)
        if ((fresh, current, target, original, now) != (project, plan, row, parent, attempts)
                or _apply(root, current, target, now, parent_id, layer_id) != (proof, applied)):
            raise p.Blocked("登记期间正式计划、原作业或分层素材已改变")
        if existing is None and any(list(storage.version(root, k)) != v for k, v in versions.items()):
            raise p.Blocked("登记期间分层文件版本改变")
        if not storage.checked(root, rel).exists() and len(_records(root, current, target)) >= _MAX_TAKES:
            raise p.Blocked("本镜正式分层登记已达上限")

    storage.publish(root, rel, p._bytes(registration), guard=guard)
    return {"status": "registered", "attempt_id": aid, "artifact": proof["artifact"], "layer": registration,
            "manual_review_required": True}
