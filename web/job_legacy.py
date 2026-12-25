"""Restricted worker for the old still-image quality path.

Old batched rendering predates per-prompt recovery receipts. A lost response
or interrupted worker is uncertain, not permission to send the batch again.
"""
from __future__ import annotations

from pathlib import Path
import sys
import tempfile
from urllib.parse import urlsplit
from uuid import uuid4

from core.asset_tasks.ledger import storage
from . import job_actions as actions, job_records as records
from .job_boundaries import checked_file, read_bytes
from .job_transport import LoopbackTransport

LEGACY_CHILD_LIMIT = 4 * 3600 + 120  # one explicit stage, bounded backend and process deadlines


def _launch_rel(start):
    return records.job_prefix(start["job_id"]) + "/launch.json"


def launch_marker(root, start):
    storage.publish(root, _launch_rel(start), storage.encoded({"legacy_launch": True}),
                    guard=lambda: records.require_revision(root, start["action"]))


def check_no_ambiguous_legacy(root, starts):
    for start in starts:
        if start["type"] != "quality_render_images":
            continue
        outcome = records.read_result(root, start)
        if outcome is not None and outcome["state"] != "uncertain":
            continue
        if storage.checked(root, _launch_rel(start)).is_file():
            raise ValueError("先前旧画质批次没有可确认终态。请核对 ComfyUI 原历史并保留回执；工作台不会重投。")


def _relative_image(root, path):
    path = Path(path)
    if path.is_absolute():
        path = path.relative_to(root)
    rel = storage.relative(path.as_posix())
    file_path, _ = checked_file(root, rel)
    if file_path.suffix.lower() not in {".png", ".jpg", ".jpeg", ".webp"}:
        raise ValueError("旧画质参考图必须是工程内常规静帧")
    return rel


def require_legacy(root, action):
    from .read_model import load_project
    from core.asset_tasks.gate import require_legacy_asset_tasks_safe
    from core.review import quality, storyboard

    project, revision = load_project(root)
    if revision != action["revision"]:
        raise actions.StaleJob()
    if not quality.enabled(project):
        raise ValueError("旧画质任务需要已启用质量审查")
    require_legacy_asset_tasks_safe(project)
    formal = project.get("production")
    if formal is not None and (not isinstance(formal, dict) or set(formal) - {"enabled", "asset_tasks", "flow"}
                               or formal.get("enabled", False) is not False):
        raise ValueError("旧画质任务不得用于正式生产或素材闸门工程")
    shots = storyboard._ordered_shots(project)
    if len(shots) > 2048 or any(s.get("production") for s in shots):
        raise ValueError("镜头超限或已配置正式生产，不可走旧画质任务")
    if any(shot.get("visual_ref_image") for shot in shots):
        raise ValueError("旧版镜头直接参考图没有独立批准；请改用已固定 SHA 的批准素材卡")
    authored_mode = project.get("mode", project.get("kind"))
    inferred = next((p.name for p in root.parents if p.name in {"mv", "comic"}), None)
    expected = authored_mode if authored_mode in ("mv", "comic") else inferred
    if expected and expected != action["mode"]:
        raise ValueError("渲染模式与当前工程不符")

    global_ref = project.get("character_ref_image")
    if global_ref:
        # The older resolver can use repository-relative or external references;
        # this web path never grants that authority.
        global_ref = _relative_image(root, storage.relative(global_ref))
    pinned = {}
    for collection, asset_id in {item for s in shots for item in storyboard._shot_asset_ids(s)}:
        card = storyboard._assets(project).get(collection, {}).get(asset_id)
        if not isinstance(card, dict) or not isinstance(card.get("references"), list):
            raise ValueError("旧画质缺少已审素材卡")
        for ref in card["references"]:
            if isinstance(ref, str) and card.get("approved") is True:
                raise ValueError("旧画质素材卡需要固定 SHA-256")
            if not isinstance(ref, dict) or ref.get("approved", card.get("approved")) is not True:
                continue
            rel = _relative_image(root, storage.relative(ref.get("path")))
            pinned[rel] = storage.ident(ref.get("sha256"), 64, "approved reference SHA-256")

    # Also fail closed for directories/destinations legacy quality will write.
    for sid in (s["shot_id"] for s in shots):
        checked_file(root, f"keyframes/{sid:03d}.png", missing_ok=True)
        checked_file(root, f"output/review/images/{sid:03d}.ok", missing_ok=True)
        for stage in ("preview", "image"):
            storage.directory(root, f"output/review/quality/{stage}/{sid:03d}")
    checked_file(root, "character_ref.png", missing_ok=True)
    storage.directory(root, "output/review/quality/anchor/000")

    from core.comfy.client import BASE_DIR
    workflow = BASE_DIR / "workflows" / "image" / f"t2i_{action['mode']}_api.json"
    if not workflow.is_file():
        raise ValueError("缺少受支持的旧画质图像工作流")
    quality.validate_quality_project(project, root)
    return project, shots, pinned, global_ref or "character_ref.png", workflow


class _QualityTransport:
    def __init__(self, root, start, selected, store, pinned, global_ref):
        self.root, self.start = root, start
        self.store, self.pinned, self.global_ref = store, pinned, global_ref
        self.transport = LoopbackTransport(selected)
        self.dispatched = False
        self.uploaded = {}

    def request(self, req, timeout, operation):
        path = urlsplit(req.full_url).path
        if req.get_method() == "POST":
            actions._verify_boundary(self.root, self.start["action"])
            if path == "/prompt" and not self.dispatched:
                marker = records.job_prefix(self.start["job_id"]) + "/dispatch.json"
                storage.publish(self.root, marker, storage.encoded({"legacy_prompt_intent": True}))
                self.dispatched = True
        return self.transport(req, timeout, operation)

    def approved_hash(self, rel):
        if rel in self.pinned:
            return self.pinned[rel]
        path = storage.checked(self.root, rel)
        if rel == self.global_ref and self.store.reference_approved(path):
            return storage.sha(read_bytes(self.root, rel, storage._IMAGE_LIMIT))
        parts = rel.split("/")
        if (len(parts) == 7 and parts[:4] == ["output", "review", "quality", "preview"]
                and parts[4].isascii() and parts[4].isdigit()):
            approved = self.store.selected("preview", int(parts[4]))
            if approved and approved["path"] == path:
                return approved["sha256"]
        raise ValueError("参考图未被当前旧画质审批所固定")

    def upload(self, path, upload_image):
        rel = _relative_image(self.root, path)
        with self.store.claim() as acquired:
            if not acquired:
                raise ValueError("参考图审核状态正在变化")
            expected = self.approved_hash(rel)
            data = read_bytes(self.root, rel, storage._IMAGE_LIMIT)
            if storage.sha(data) != expected:
                raise ValueError("参考图与原审批字节不符")
        # Freeze approved bytes in a distinct image name, never overwrite a
        # server-side input from another shot or another project.
        storage.image_metadata(data, Path(rel).suffix.lower())
        with tempfile.TemporaryDirectory(prefix="workbench-quality-") as tmp:
            frozen = Path(tmp) / (uuid4().hex + Path(rel).suffix.lower())
            frozen.write_bytes(data)
            name = upload_image(frozen)
        if name != frozen.name:
            raise ValueError("服务返回的参考图名称与冻结字节不符")
        self.uploaded[name] = (rel, expected)
        return name

    def queue(self, graph, queue_prompt, preflight=True):
        with self.store.claim() as acquired:
            if not acquired:
                raise ValueError("候选审核状态正在变化")
            for node in graph.values():
                if node.get("class_type") != "LoadImage":
                    continue
                name = node.get("inputs", {}).get("image")
                if name not in self.uploaded:
                    raise ValueError("工作流含未经当前批准的输入图")
                rel, expected = self.uploaded[name]
                if (self.approved_hash(rel) != expected
                        or storage.sha(read_bytes(self.root, rel, storage._IMAGE_LIMIT)) != expected):
                    raise ValueError("提交前参考图审核已变化")
            return queue_prompt(graph, preflight=preflight)


def execute_legacy(root, start):
    from unittest.mock import patch
    from core.comfy import client as comfy
    from core.review import quality
    from .job_monitor import _selected_endpoint
    from .jobs import _current

    action = start["action"]
    transport = None
    try:
        _current(root, action)
        project, shots, pinned, anchor, workflow = require_legacy(root, action)
        selected = _selected_endpoint()
        transport = _QualityTransport(root, start, selected, quality.CandidateStore(root), pinned, anchor)
        upload_image, queue_prompt = comfy.upload_image, comfy.queue_prompt
        # The core quality runner remains the approval and render authority.
        # These patches exist only inside this dedicated child interpreter.
        with (comfy.scoped_transport(selected, transport.request),
              patch.object(comfy, "free_vram", lambda: None),
              patch.object(comfy, "upload_image", lambda path: transport.upload(path, upload_image)),
              patch.object(comfy, "queue_prompt", lambda g, **kw: transport.queue(g, queue_prompt, **kw))):
            quality.render_frames(workflow, project, shots, root / "keyframes", action["mode"])
        return actions.classify({"status": "success"})
    except actions.StaleJob:
        if transport is None or not transport.dispatched:
            return "blocked", None, actions.error_for("stale_revision")
    except quality.QualityPending:
        return actions.classify({"status": "needs_review"})
    except (OSError, ValueError, TypeError, RuntimeError, KeyError):
        if transport is None or not transport.dispatched:
            return "blocked", None, actions.error_for("blocked")
    return actions.classify({"status": "uncertain"})


def main(argv=None):
    args = sys.argv[1:] if argv is None else argv
    if len(args) != 2:
        return 2
    root = storage.root_path(args[0])
    start = records.read_start(root, args[1])
    if (start["type"] != "quality_render_images" or records.read_result(root, start) is not None
            or storage.document(root, _launch_rel(start)) != {"legacy_launch": True}):
        return 2
    with storage.claim(root, records.job_prefix(start["job_id"]) + "/child", create=True) as child:
        if not child:
            return 2
        # Claim a one-shot child ticket, never replay a lost POST by invoking
        # the fixed worker directly against an existing workbench receipt.
        ticket = records.job_prefix(start["job_id"]) + "/child-ticket.json"
        if storage.checked(root, ticket).exists():
            return 2
        storage.publish(root, ticket, storage.encoded({"claimed": True}))
        state, result, error = execute_legacy(root, start)
        records.write_result(root, start, state, result=result, error=error)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
