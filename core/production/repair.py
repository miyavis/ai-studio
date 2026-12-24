"""Plan one conservative visual repair; never mutate, approve, queue or retry."""
from __future__ import annotations

import copy
import io
import json
import re
from pathlib import Path

from PIL import Image

from . import qwen_visual, routing
from .control_compat import is_z_image_repair
from .assets import plan_assets
from .qc import inspect_shot, project_path, sha256_file
from .repair_preview import preview_canvas

_LOCAL = {"face": "面部细节", "hand": "手部及抓握", "prop": "道具细节"}
_GEOMETRY = {"pose": "动作姿态", "depth": "镜头透视及布局", "canny": "轮廓与边缘"}
_ROLES = {"identity": "角色身份", "wardrobe": "服装与配饰"}
DEFECTS = (*_LOCAL, *_GEOMETRY, *_ROLES, "motion", "timing")
_SHA = re.compile(r"[0-9a-f]{64}\Z")
_ID = re.compile(r"[0-9a-f]{32}\Z")


def _object(value, field):
    if not isinstance(value, dict):
        raise ValueError(f"{field} 必须是对象。")
    return value


def _matches(pattern, value):
    return isinstance(value, str) and bool(pattern.fullmatch(value))


def _approved(spec, label):
    spec = _object(spec, label)
    if spec.get("approved") is not True or not _matches(_SHA, spec.get("sha256")):
        raise ValueError(f"{label} 需要明确批准的项目内相对路径和小写 SHA-256。")
    if not isinstance(spec.get("path"), str) or not spec["path"].strip():
        raise ValueError(f"{label} 缺少路径。")
    return spec


def _candidate(project, shot, root, route, candidate, plan_id):
    """Check the authenticated receipt supplied by the current-plan pipeline."""
    candidate = _object(candidate, "candidate")
    sid = shot["shot_id"]
    if (route.get("status") != "ready" or not _matches(_SHA, route.get("route_id"))
            or candidate.get("status") != "rendered" or not _matches(_SHA, candidate.get("plan_id"))
            or candidate["plan_id"] != plan_id
            or type(candidate.get("shot_id")) is not int or candidate["shot_id"] != sid
            or candidate.get("route_id") != route["route_id"]
            or not _matches(_ID, candidate.get("attempt_id")) or not _matches(_ID, candidate.get("render_id"))):
        raise ValueError("候选必须是当前已审批计划内同一分镜、同一路由的成功尝试。")
    artifact = _object(candidate.get("artifact"), "candidate.artifact")
    if not _matches(_SHA, artifact.get("sha256")) or artifact.get("kind") != route.get("media_type"):
        raise ValueError("候选缺少与路线一致的类型和内容摘要。")
    path, relative = project_path(root, artifact.get("path"))
    base = root / "output" / "production" / "candidates" / str(sid) / candidate["render_id"]
    if path.parent != base or path.stem != "candidate" or path.resolve() != path:
        raise ValueError("候选路径不属于此渲染记录，或使用了链接。")
    qc = inspect_shot(project, shot, root, artifact, route)
    if qc["status"] in {"blocked", "failed"} or qc["metrics"]["objective_status"] != "pass":
        problems = [c["message"] for c in qc["checks"] if c["status"] in {"blocked", "failed"}]
        raise ValueError("候选未通过技术质检，先检查源文件、输出或参数。 " + " ".join(problems))
    return path, {"path": relative, "sha256": artifact["sha256"], "kind": artifact["kind"],
                  **{k: candidate[k] for k in ("plan_id", "shot_id", "attempt_id", "route_id")}}, qc["artifacts"][0]


def _proposed_shot(shot, defect, payload, pin, metadata):
    proposed = copy.deepcopy(shot)
    settings = proposed.setdefault("production", {})
    existing = settings.setdefault("assets", {})
    allowed = {"prompt"}
    if defect in _LOCAL:
        allowed.add("mask")
        if "continuity" in settings:
            raise ValueError("此镜头锁定了跨镜信号；当前局部修复图不同时消费锁定参考，不能用源图默默替代。")
        mask = _approved(payload.get("mask", (existing.get("repair") or {}).get("mask")), "局部遮罩")
        if set(mask) != {"path", "sha256", "approved"}:
            raise ValueError("局部遮罩只接受 path、sha256、approved。")
        settings["assets"] = {"reference_slots": [], "repair": {
            "source": {"path": pin["path"], "sha256": pin["sha256"]}, "mask": mask}}
        for side in ("width", "height"):
            settings[side] = metadata[side]
    elif defect in _GEOMETRY:
        allowed.add("controls")
        new_controls = _object(payload.get("controls", {}), "controls")
        if set(new_controls) - {defect}:
            raise ValueError("每次定向修复只能替换与缺陷匹配的一种控制图。")
        controls = existing.setdefault("controls", {})
        controls[defect] = _approved(new_controls.get(defect, controls.get(defect)), defect)
    elif defect in _ROLES:
        allowed.add("reference_slots")
        if "continuity" in settings:
            if "reference_slots" in payload:
                raise ValueError("已锁定的参考槽不能被修复建议覆盖；先显式编辑连续性组或镜头变化并审核。")
        else:
            slots = payload.get("reference_slots", existing.get("reference_slots"))
            if not isinstance(slots, list) or not any(isinstance(r, dict) and r.get("role") == defect for r in slots):
                raise ValueError(f"需要含 {defect} 的已批准显式参考图槽。")
            existing["reference_slots"] = slots
    if set(payload) - allowed:
        raise ValueError("repair-assets 包含与缺陷不匹配的字段。")
    if "prompt" in payload:
        prompt = payload["prompt"]
        if not isinstance(prompt, str) or not 0 < len(prompt.strip()) <= 6000:
            raise ValueError("修复提示词必须是 1–6000 字符的非空文本。")
        settings["prompt"] = prompt.strip()
    elif defect in _LOCAL:
        original = settings.get("prompt", proposed.get("keyframe_t2i_prompt", ""))
        settings["prompt"] = (original.strip() + "\n" if isinstance(original, str) and original.strip() else "") + (
            f"只修复目标区域的{_LOCAL[defect]}，保持原图风格、角色与其余内容不变。")
    return proposed


def _matches_workflow(defect, wf):
    if not isinstance(wf, dict) or not isinstance(wf.get("bindings"), dict) or not isinstance(wf.get("output"), dict):
        return False
    bindings = wf["bindings"]
    media = wf["output"].get("media_type")
    if defect == "motion":
        return media == "video" and "source" in bindings and "prompt" in bindings
    if media != "image":
        return False
    if defect in _LOCAL:
        return {"source", "mask", "prompt"} <= bindings.keys()
    if defect in _GEOMETRY:
        return defect in bindings
    return "ref_1" in bindings


def _with_shot(project, shot):
    if "shots" not in project:
        return project
    return project | {"shots": [shot if s["shot_id"] == shot["shot_id"] else s for s in project["shots"]]}


def _render_inputs(prepared):
    """Compare the output-rooted graph, ignoring names and seed-only rerolls."""
    _, graph, bindings, bound, output = prepared
    pins = {(bindings[label]["node"], bindings[label]["input"]): record["sha256"]
            for label, record in bound.items()}
    nodes = [output["node"]]
    ids = {nodes[0]: 0}

    def canonical_value(value):
        # Every list in a validated graph is a link, including nested Qwen slots.
        if isinstance(value, list):
            node, slot = value
            if node not in ids:
                ids[node] = len(nodes)
                nodes.append(node)
            return ("link", ids[node], slot)
        if isinstance(value, dict):
            return ("map", {k: canonical_value(v) for k, v in sorted(value.items())})
        return ("scalar", value)

    result = []
    for node in nodes:
        spec = graph[node]
        cls = spec["class_type"]
        values = {}
        for field, value in sorted(spec["inputs"].items()):
            if field == "filename_prefix" and node == output["node"]:
                continue
            # A different literal random seed is not a targeted intervention.
            if type(value) is int and (cls, field) in {
                    ("KSampler", "seed"), ("KSamplerAdvanced", "noise_seed")}:
                continue
            if (node, field) in pins:
                values[field] = ("asset", pins[node, field])
            else:
                values[field] = canonical_value(value)
        result.append((cls, values))
    # JSON distinguishes bool/int/float values, unlike Python equality.
    return json.dumps(result, sort_keys=True, ensure_ascii=False, allow_nan=False)


def _verified_edit(project, shot, root, defect, previous_inputs, options):
    errors = []
    for workflow_id in options:
        shot["production"]["workflow"] = workflow_id
        proposed_project = _with_shot(project, shot)
        assets = plan_assets(proposed_project, shot, root)
        if assets["status"] != "ready" or assets.get("warnings"):
            errors.append(f"{workflow_id}: 修复素材未通过审核：" + "; ".join(assets["blocked_reasons"] + assets["warnings"]))
            continue
        if defect in _ROLES and not any(r.get("reference_role") == defect for r in assets["refs"]):
            errors.append(f"{workflow_id}: 未找到所需的已批准参考角色。")
            continue
        route, prepared = routing._prepare(proposed_project, shot, root, assets, None)
        if route["status"] != "ready":
            errors.append(f"{workflow_id}: " + "; ".join(route["blocked_reasons"]))
            continue
        if _render_inputs(prepared) == previous_inputs:
            errors.append(f"{workflow_id}: 路由未改变，不建议原参数重抽。")
            continue
        _, graph, bindings, bound, _ = prepared
        if defect in _LOCAL and not (qwen_visual.is_qwen_repair(graph, bound) or is_z_image_repair(graph, bound)):
            errors.append(f"{workflow_id}: 未证明最终合成保留遮罩外原图。")
            continue
        if defect == "motion":
            prompt = bindings["prompt"]
            wan_nodes = [n["inputs"] for n in graph.values()
                         if n["class_type"] in {"WanImageToVideo", "WanFirstLastFrameToVideo"}]
            if (not wan_nodes or not all(n.get("positive") == [prompt["node"], 0]
                                         and routing._independent_camera_negative(graph, n.get("negative"), prompt["node"])
                                         for n in wan_nodes)
                    or graph[prompt["node"]]["class_type"] != "CLIPTextEncode"
                    or prompt["input"] != "text" or bound["source"].get("role") != "storyboard_frame"):
                errors.append(f"{workflow_id}: 未证明提示词驱动已批准起始帧的运动条件。")
                continue
        return route, prepared, assets
    raise ValueError("没有同时满足所需约束的已注册图：" + " | ".join(errors))


def _stage(shot, route, assets):
    return {"workflow_id": route["workflow_id"], "workflow_sha256": route["workflow_sha256"],
            "route_id": route["route_id"], "shot_production": copy.deepcopy(shot["production"]),
            "asset_fingerprint": assets["fingerprint"], "capability_status": route["capability_status"],
            "estimate": route["estimate"]}


def plan_shot_repair(project, shot, project_dir, route, candidate, defect, *,
                     target_workflow=None, attempts=None, max_attempts=3, repair_assets=None, plan_id):
    """Return read-only recommendations for an authenticated, technically valid candidate.

    The caller checks current-plan approval and opens the immutable attempt receipt.
    Proposed settings are not an approval. Project edits require a fresh plan and review.
    """
    result = {"schema_version": 1, "status": "blocked", "defect": defect if isinstance(defect, str) else None,
              "automatic": False, "candidate": None, "full_quality": None, "preview": None}
    try:
        if defect not in DEFECTS:
            raise ValueError("请选择支持的人工缺陷类型。")
        if (type(attempts) is not int or attempts < 1 or type(max_attempts) is not int
                or not 1 <= max_attempts <= 10):
            raise ValueError("需要实际尝试次数及 1–10 的尝试上限。")
        remaining = max(0, max_attempts - attempts)
        result["budget"] = {"observed_attempts": attempts, "maximum_for_this_advice": max_attempts,
                            "remaining": remaining, "automatic_retry": False}
        if not remaining and defect != "timing":
            raise ValueError("本次建议的尝试预算已用完，先审查已有候选。")
        opts = _object({} if repair_assets is None else repair_assets, "repair-assets")
        root = Path(project_dir).resolve(strict=True)
        path, pin, metadata = _candidate(project, shot, root, route, candidate, plan_id)
        result["candidate"] = pin
        is_video = pin["kind"] == "video"
        if is_video != (defect in {"motion", "timing"}):
            raise ValueError("此缺陷需要对应的静帧或视频候选。视频局部问题先回到经审批的静帧。")
        current_assets = plan_assets(project, shot, root)
        current, current_graph = routing._prepare(project, shot, root, current_assets, None)
        if (current_assets["status"] != "ready" or current["status"] != "ready"
                or current["route_id"] != route["route_id"]):
            raise ValueError("当前工作流或素材与候选的路线不一致，请重新计划和审核。")
        if defect == "timing":
            if opts or target_workflow is not None:
                raise ValueError("节奏修改在时间线人工处理，不接收工作流或修复素材。")
            result.update(status="needs_review", action="edit_timeline", timing=current["timing"],
                          next_step="核对实际切点、动作与已标注时点，按需剪切或调整时间线后重新计划和审核。")
            return result
        proposed = _proposed_shot(shot, defect, opts, pin, metadata)
        workflows = project["production"]["workflows"]
        options = sorted(k for k, wf in workflows.items() if _matches_workflow(defect, wf))
        if target_workflow is not None:
            if target_workflow not in options:
                raise ValueError("目标工作流未注册或没有对应的缺陷绑定。")
            options = [target_workflow]
        elif current["workflow_id"] in options:
            options.remove(current["workflow_id"])
            options.insert(0, current["workflow_id"])
        if not options:
            raise ValueError("未注册支持该缺陷所需绑定的工作流。")
        checked, prepared, assets = _verified_edit(project, proposed, root, defect, _render_inputs(current_graph), options)
        if defect in _LOCAL:
            # A mostly-white mask is a global reroll disguised as a local repair.
            with Image.open(io.BytesIO(routing._asset_bytes(root, assets["mask"]))) as mask:
                histogram = mask.convert("L").histogram()
            edited = sum(histogram[1:]) / sum(histogram)
            if edited > 0.5:
                raise ValueError("局部修复遮罩覆盖超过画面一半，请缩小遮罩或人工选择重绘。")
        full = _stage(proposed, checked, assets)
        if remaining >= 2:
            dimensions, preview_reason = preview_canvas(prepared)
        else:
            dimensions, preview_reason = None, "预算只余一次，不建议额外预览。"
        preview = None
        if dimensions:
            small = copy.deepcopy(proposed)
            small["production"].update(dimensions)
            preview_project = _with_shot(project, small)
            small_assets = plan_assets(preview_project, small, root)
            checked_small = routing.plan_route(preview_project, small, root, small_assets)
            if (checked_small["status"] == "ready" and checked_small["route_id"] != checked["route_id"]
                    and small_assets["fingerprint"] == assets["fingerprint"]):
                preview = _stage(small, checked_small, small_assets) | dimensions
            else:
                preview_reason = "缩小画幅后的路线或素材与已审核约束不一致。"
        if sha256_file(path) != pin["sha256"]:
            raise ValueError("候选在生成建议期间发生变化，请重新核对。")
        result.update(status="ready", action=("masked_repair" if defect in _LOCAL else
                     "control_reroute" if defect in _GEOMETRY else "reference_reroute" if defect in _ROLES else "motion_reroute"),
                      full_quality=full, preview=preview, preview_reason=preview_reason,
                      next_step="仅在人工选中方案后写入镜头设置；重新计划、查看并批准对应路线，再逐次渲染。")
        if defect in _LOCAL:
            previous_bindings = current_assets["binding_requirements"]
            result["mask"] = {"edit_fraction": round(edited, 6), "preserves_black_pixels": True,
                              "replaced_bindings": [b for b in previous_bindings if b not in {"source", "mask"}],
                              "basis": "定向补绘绑定原候选与遮罩；不再输入旧参考或控制图，遮罩内仍需人工核对。"}
        return result
    except (ValueError, TypeError, OSError, RuntimeError, KeyError, OverflowError) as exc:
        return result | {"status": "blocked", "blocked_reasons": [str(exc)]}
