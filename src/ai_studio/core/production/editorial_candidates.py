"""Formal, explicitly authored whole-shot edits. These are neither native jobs nor fixed mattes."""
from fractions import Fraction
import json
from pathlib import Path
import tempfile
import time

from ai_studio.core.asset_tasks.ledger import storage
from ai_studio.core.media.publication import publish_file
from . import layer_candidates as layers, mouth_repair as media, pipeline as p
from .shot_recovery import lock_dir, same_effect_pending
from .video_commands import _approved_video


KIND = "editorial-replacement"
_EXTENSIONS = {"source-media": {".png", ".jpg", ".jpeg", ".webp", ".mp4", ".mov", ".mkv", ".webm"},
               "edit-recipe": {".json", ".txt", ".md"}, "job-history": {".json"}}
_BINDING = ("kind", "layer_id", "plan_id", "parent_attempt_id", "retained_frames", "registered_ns", "artifact")


def review_binding(layer):
    """Safe UI and review projection. attempt_id already binds every proof field."""
    return {k: layer[k] for k in _BINDING} if layer.get("kind") == KIND else layer


def _require(ok, msg):
    if not ok:
        raise p.Blocked(msg)


def _text(s):
    return isinstance(s, str) and 0 < len(s.strip()) <= 2048 and s == s.strip()


def _fields(pin):
    return {k: pin[k] for k in ("path", "sha256")}


def _scope(plan, row, attempts, parent_id):
    retained = layers._retained(plan, row)
    route, sid = row["route"], row["shot_id"]
    _require(Fraction(str(route["timing"]["fps"])) == 24, "整镜返工必须使用当前 24fps 正式计划")
    parent = next((a for a in attempts if a["attempt_id"] == parent_id and a["status"] == "rendered"
                   and a["shot_id"] == sid and a["route_id"] == route["route_id"] and a["plan_id"] == plan["plan_id"]
                   and a.get("artifact", {}).get("kind") == "video" and not a.get("layer")), None)
    _require(parent is not None and not any(a["status"] in {"submitted", "unconfirmed"} for a in attempts),
             "原生父候选或当前计划不匹配，或仍有待核对原作业")
    return retained, parent


def _approved_sources(plan):
    """Allow exact frozen route assets, not arbitrary project output paths."""
    approved = set()
    for row in plan["shots"]:
        route = row["route"]
        records = [route.get("director_source"), *(route.get("asset_task_gate") or {}).get("task_pins", ())]
        approved.update((i["path"], i["sha256"]) for i in records
                        if isinstance(i, dict) and isinstance(i.get("path"), str) and isinstance(i.get("sha256"), str))
    return approved


def _spec(root, spec, parent, still, approved, *, pin):
    _require(isinstance(spec, dict) and set(spec) == {"reason", "authorization", "artifact", "sources"}
             and _text(spec["reason"]) and _text(spec["authorization"]), "须明确填写整镜修改理由和创作授权")
    items, artifact = spec["sources"], spec["artifact"]
    _require(isinstance(items, list) and 1 <= len(items) <= 16, "需明确登记 1–16 项来源")
    _require(isinstance(artifact, dict) and set(artifact) == {"path", "sha256"}, "须固定返工片段及摘要")
    roles, names, media_hashes = set(), set(), {parent["sha256"]}
    allowed = approved | {(i["path"], i["sha256"]) for i in (parent, still)}
    for record in [*items, artifact]:
        is_output = record is artifact
        role = None if is_output else record.get("role") if isinstance(record, dict) else None
        _require(is_output or isinstance(record, dict) and set(record) == {"role", "path", "sha256"}
                 and isinstance(role, str) and role in _EXTENSIONS, "无效的来源角色或字段")

        p._id(record["sha256"], 64, "source/artifact SHA-256")
        rel = storage.relative(record["path"])
        _require(rel == record["path"] and (rel.startswith("source/") or role == "source-media" and (rel, record["sha256"]) in allowed)
                 and rel.casefold() not in names, "素材须使用独立的项目内 source/ 路径或当前父片/首帧")
        names.add(rel.casefold())
        ext = Path(rel).suffix.lower()
        _require(ext in ({".mp4"} if is_output else _EXTENSIONS[role]), "来源类型与媒体格式不匹配")
        path, bound = pin(root, _fields(record))
        _require(bound == _fields(record), "素材路径或 SHA-256 改变")
        if not is_output:
            roles.add(role)
            if role == "source-media":
                media_hashes.add(bound["sha256"])
            elif role == "job-history":
                # Local archived Comfy history, not an independent online verification.
                raw = storage.bounded(root, rel, 2 << 20)
                _require(p._sha(raw) == bound["sha256"], "本地作业历史在读取时改变")
                history = json.loads(raw)
                _require(isinstance(history, dict), "无效的本地作业历史")
                status, prompt = history.get("status"), history.get("prompt")
                _require(isinstance(status, dict) and status.get("completed") is True
                         and status.get("status_str") == "success" and isinstance(prompt, list) and len(prompt) >= 3
                         and isinstance(prompt[1], str) and 0 < len(prompt[1]) <= 128
                         and isinstance(prompt[2], dict) and prompt[2] and isinstance(history.get("outputs"), dict)
                         and history["outputs"], "本地作业历史未包含成功作业、图或输出")
            else:
                _require(path.stat().st_size <= 2 << 20, "剪辑说明超出大小限制")
    _require("source-media" in roles and roles & {"edit-recipe", "job-history"}, "缺少来源媒体或制作依据")
    _require(artifact["sha256"] not in media_hashes, "返工成品不得与原生父片或来源媒体相同")


def _proof(root, plan, row, attempts, parent_id, spec, decoded, *, pin=layers._pin):
    p._id(parent_id, 32, "original attempt_id")
    p._id(decoded, 64, "decoded RGB SHA-256")
    retained, parent = _scope(plan, row, attempts, parent_id)
    route, sid = row["route"], row["shot_id"]
    _, original = pin(root, _fields(parent["artifact"]))
    _, still = pin(root, _fields(route["director_source"]))
    _spec(root, spec, original, still, _approved_sources(plan), pin=pin)
    proof = {"schema_version": 1, "kind": KIND, "plan_id": plan["plan_id"], "shot_id": sid,
             "route_id": route["route_id"], "parent_attempt_id": parent_id, "parent_artifact": original,
             "parent_sha256": p._sha(p._bytes(parent)), "approval_sha256": layers._approval_sha(root, plan["plan_id"]),
             "still": still, "spec": spec, "retained_frames": retained, "decoded_rgb_sha256": decoded}
    lid = p._sha(p._bytes(proof))
    return proof | {"layer_id": lid, "artifact": {"path": f"output/production/editorials/{sid}/{lid}/candidate.mp4",
                                                  "sha256": spec["artifact"]["sha256"], "kind": "video"}}


def read(root, plan, row, attempts, aid, raw, proof, *, observe=None, only_layer=None):
    if only_layer is not None and proof["layer_id"] != only_layer:
        return None
    # Editorial inputs can be revised by external editing tools; do not trust even
    # restored file times or the fixed-matte UI version cache for these sources.
    pin = layers._pin
    expected = _proof(root, plan, row, attempts, proof["parent_attempt_id"], proof["spec"],
                      proof["decoded_rgb_sha256"], pin=pin)
    stamp = proof["registered_ns"]
    _require(type(stamp) is int and 0 < stamp < 2**63 and p._bytes(expected | {"registered_ns": stamp}) == raw
             and aid == layers._selection_id(expected) and all(aid != a["attempt_id"] for a in attempts),
             "整镜返工登记与当前来源、计划或候选 ID 不一致")
    pin(root, _fields(expected["artifact"]))
    return {"attempt_id": aid, "status": "rendered", "plan_id": plan["plan_id"], "shot_id": row["shot_id"],
            "route_id": row["route"]["route_id"], "artifact": expected["artifact"], "layer": proof}


def _decode(path, row):
    timing, source = row["route"]["timing"], row["route"]["director_source"]
    info = media._probe(path, silent=True)
    _require(info["codec"] == "h264" and media._alignment(info) == (
        source["width"], source["height"], timing["frames"], "24"), "返工片须为与批准画布、保留帧数完全一致的 24fps 无声 H.264")
    raw = media._run([*media._decode_args(path, timing["frames"]), "-progress", "pipe:1", "-nostats",
                      "-f", "hash", "-hash", "sha256", "pipe:1"], timeout=120).decode("ascii")
    stats = dict(line.split("=", 1) for line in raw.splitlines() if "=" in line)
    _require(stats.get("progress") == "end" and stats.get("frame") == str(timing["frames"]),
             "全片实际解码帧数不符")
    return p._id(stats.get("SHA256"), 64, "decoded RGB SHA-256")


def register(project_dir, sid, parent_id, plan_id, spec):
    """Register an original local, author-declared edit. No GPU submission or visual approval."""
    p._id(plan_id, 64, "plan_id")
    root, project, plan, row, parent = _approved_video(project_dir, sid, parent_id)
    _require(plan["plan_id"] == plan_id and project["production"]["kind"] == "comic", "不是当前已批准的漫剧视频计划")
    with storage.claim(root, lock_dir(sid), create=True) as acquired:
        _require(acquired, "该镜头正在执行其他操作")
        attempts = p._receipts(root, plan_id, sid)
        def no_pending(records):
            _require(not same_effect_pending(root, sid, plan_id, row["route"]["route_id"], records),
                     "当前或历史计划的同一路线仍有未核对作业")
        no_pending(attempts)
        _, current_parent = _scope(plan, row, attempts, parent_id)
        _require(parent == current_parent, "原生父片已改变")
        original, still = _fields(parent["artifact"]), _fields(row["route"]["director_source"])
        _spec(root, spec, original, still, _approved_sources(plan), pin=layers._pin)
        with tempfile.TemporaryDirectory(prefix=".editorial-", dir=root) as tmp:
            private = Path(tmp) / "candidate.mp4"
            incoming = storage.checked(root, spec["artifact"]["path"])
            media._snapshot(incoming, private, spec["artifact"])
            decoded = _decode(private, row)
            pins = [original, still, *spec["sources"], spec["artifact"]]
            versions = {i["path"]: storage.version(root, i["path"]) for i in pins}
            proof = _proof(root, plan, row, attempts, parent_id, spec, decoded)
            aid = layers._selection_id(proof)
            _require(not any(aid == a["attempt_id"] for a in attempts), "候选 ID 与原生作业冲突")

            _require(len(p._bytes(proof | {"registered_ns": 2**63 - 1})) <= layers._RECORD_LIMIT,
                     "整镜登记超出 64 KiB，减少来源路径或说明篇幅")
            rel = f"{layers._directory(plan, sid)}/{aid}.json"
            existing = layers.get(root, plan, row, attempts, aid)
            artifact = proof["artifact"]
            def guard():
                _, fresh, current, target, native = _approved_video(root, sid, parent_id)
                now = p._receipts(root, plan_id, sid)
                no_pending(now)
                _require((fresh, current, target, native, now) == (project, plan, row, parent, attempts)
                         and layers._approval_sha(root, plan_id) == proof["approval_sha256"]
                         and all(storage.version(root, k) == v for k, v in versions.items()), "登记期间素材或审批发生变化")
                _require(storage.checked(root, rel).exists() or len(layers._records(root, plan, row)) < layers._MAX_TAKES,
                         "单镜正式返工登记已达上限")
            guard()
            if existing is not None:
                return {"status": "registered", "attempt_id": aid, "artifact": artifact,
                        "layer": existing["layer"], "manual_review_required": True}
            dst = storage.checked(root, artifact["path"], mkdir=True)
            if not dst.exists():
                publish_file(private, dst, artifact["sha256"], guard=guard)
            private.unlink()  # POSIX publication hardlinks the staged bytes.
            layers._pin(root, artifact)
            registration = proof | {"registered_ns": time.time_ns()}
            def publish_guard():
                guard()
                layers._pin(root, artifact)
            storage.publish(root, rel, p._bytes(registration), guard=publish_guard)
            guard()
            result = layers.get(root, plan, row, attempts, aid)
            _require(result is not None and result["layer"] == registration, "写入后整镜登记未通过核验")
            return {"status": "registered", "attempt_id": aid, "artifact": artifact, "layer": registration,
                    "manual_review_required": True}
