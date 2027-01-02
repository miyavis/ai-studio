"""Opt-in, hash-pinned routing for local *visual-only* ComfyUI API graphs.

Planning never contacts a server. Dispatch checks the same route against fresh
/object_info, uploads only approved stills and writes a new review candidate.
This adapter deliberately has no generic node escape hatch or paid API fallback.
"""
from __future__ import annotations

import io
import json
from pathlib import Path
import re
import subprocess
import tempfile
import time
import uuid

from PIL import Image

from ai_studio.core.comfy import client as comfy_client
from ai_studio.core.director.camera import normalize_camera, still_direction
from ai_studio.core.director.continuity import still_continuity
from . import qwen_visual
from .control_compat import is_z_image_graph, validate_control_canvas, validate_control_graph
from .image_contract import display_size, expected_canvas, require_canvas
from .krea_visual import is_krea_graph, validate_krea_graph
from .prompt_contract import apply_still_prompts
from .visual_route.graph import _CONTROL_SCALARS, _graph_checks, _live_checks, _qwen_groups, _qwen_wire
from .visual_route.inputs import (
    _HASH, _MAX_IMAGE, _MAX_OUTPUT, _asset_bytes, _asset_path, _binding_assets, _canonical,
    _check_image, _contained, _digest, _need, _obj, _read, _relative, _text,
)
from .visual_route.outputs import LocalVisualClient, _candidate_base, _output_entry, _silent_video
from .visual_route.shots import (
    _check_previs_controls, _classify, _estimate, _independent_camera_negative, _scalar, _timing,
)


_ERRORS = (ValueError, TypeError, KeyError, OSError, RuntimeError, OverflowError,
           subprocess.SubprocessError, Image.DecompressionBombError)


def _prepare(project, shot, project_dir, asset_plan, capabilities, *, _flow_snapshot=None, _image_contracts=None,
             _asset_snapshot=None, _director_snapshot=None):
    sid = shot.get("shot_id") if isinstance(shot, dict) else None
    plan = {"schema_version": 1, "shot_id": sid, "status": "blocked", "workflow_id": None,
            "workflow_type": None, "media_type": None, "category": None, "reason": None, "route_id": None,
            "timing": None, "estimate": _estimate({}), "capability_status": "unchecked",
            "required_nodes": [], "verified_nodes": [], "blocked_reasons": []}
    try:
        root = Path(project_dir).resolve(strict=True)
        prod = _obj(_obj(project, "project").get("production", {}), "project.production")
        _need(prod.get("enabled") is True, "production route is not explicitly enabled")
        _need(type(sid) is int and sid > 0, "shot_id must be a positive integer")
        st = _obj(shot.get("production", {}), "shot.production")
        from . import director_phase, director_video
        director = director_phase.settings(project)
        camera = normalize_camera(st["camera"]) if "camera" in st else None
        category, reason = _classify(project, shot, prod, st)
        plan.update(category=category, reason=reason, timing=_timing(project, shot, prod, st))
        continuity = None
        current = next(s for s in project.get("shots", [shot]) if s["shot_id"] == sid)
        current_settings = current.get("production")
        locked = isinstance(current_settings, dict) and "continuity" in current_settings
        if locked or "continuity" in st or "continuity" in _obj(asset_plan, "asset plan"):
            _need(current == shot, "continuity requires the current shot from project.shots; re-plan and approve")
            from .assets import plan_assets
            fresh = plan_assets(project, shot, root)
            _need(fresh.get("continuity") is not None and fresh["status"] == "ready",
                  "continuity input cannot be revalidated: " + "; ".join(fresh["blocked_reasons"]))
            _need(fresh == asset_plan, "continuity asset plan differs from current inputs; re-plan and approve")
            continuity = fresh["continuity"]
        task_gate = None
        if "asset_tasks" in prod:
            from ai_studio.core.asset_tasks.gate import shot_gate
            task_gate = (shot_gate(project, shot, root, asset_plan, _snapshot=_asset_snapshot)
                         if _asset_snapshot is not None else shot_gate(project, shot, root, asset_plan))
            if task_gate is not None:
                plan["asset_task_gate"] = task_gate
                _need(task_gate["status"] == "ready", "asset task dependencies blocked: " + "; ".join(task_gate["blocked_reasons"]))
                from .assets import plan_assets
                _need(plan_assets(project, shot, root) == asset_plan,
                      "asset task route requires current actual asset bindings; re-plan and approve")
        flow_evidence = None
        intent = None
        if "flow" in prod:
            from ai_studio.core.asset_tasks.flows import flow_intent
            intent = _flow_snapshot if _flow_snapshot is not None else flow_intent(project,root)
            if intent is not None:
                flow_evidence = {"mode": intent.get("mode"), "formal_ready":intent.get("formal_ready"),
                                 "intent_sha256":_canonical(intent)}
                plan["production_flow"] = flow_evidence
                _need(intent.get("formal_ready") is True, "editorial flow blocked: " + "; ".join(intent.get("blocked_reasons",[])))
        if director and intent and intent.get("timeline_id"):
            current = next(item for item in intent["timeline"]["shots"] if item["shot_id"] == sid)
            hz = intent["timeline"]["fps"]
            begin, end = current["start_frame"], current["end_frame"]
            notes = [{"label": m["label"], "frame": m["frame"], "offset_frame": m["frame"] - begin}
                     for m in intent["timeline"]["markers"] if begin <= m["frame"] < end]
            plan["timing"] = {"fps": hz, "start_frame": begin, "end_frame": end,
                              "duration": (end - begin) / hz, "frames": end - begin, "markers": notes}
        if director and director["phase"] == "video":
            snapshot = _director_snapshot or director_phase.frame_snapshot(root, project, director)
            source = director_phase.chosen_source(root, shot, asset_plan, snapshot, intent)
            return director_video.prepare_route(root, project, shot, st, director, plan, source, camera,
                                                capabilities, intent, _carry_recipe=snapshot.get("carry_recipes", {}).get(str(sid)))
        routes = _obj(prod.get("routes", {}), "routes")
        wid = _text(st["workflow"] if "workflow" in st else routes.get(category, routes.get("default")),
                    "registered workflow for " + category)
        plan["workflow_id"] = wid
        wf = _obj(_obj(prod.get("workflows"), "workflows").get(wid), "workflow " + wid)
        version = _text(wf.get("version"), "workflow version")
        graph_path = _contained(root, wf.get("path"))
        _need(graph_path.suffix.lower() == ".json", "workflow must be an API JSON file")
        data = _read(graph_path, 2 << 20)
        pin = _text(wf.get("sha256"), "workflow sha256").lower()
        _need(_HASH.fullmatch(pin) and _digest(data) == pin, "workflow SHA-256 mismatch; review and re-pin graph")
        graph = _obj(json.loads(data.decode("utf-8-sig")), "API graph")
        assets = _binding_assets(asset_plan, sid)
        _check_previs_controls(root, project, shot, assets)
        binds, out = _obj(wf.get("bindings"), "workflow bindings"), _obj(wf.get("output"), "workflow output")
        if director:
            _need(out.get("media_type") == "image", "首帧阶段只能用已登记的静帧工作流")
            from ai_studio.core.asset_tasks.render import _requires_qwen_research
            if _requires_qwen_research(graph):
                _need(st.get("workflow") == wid and director.get("qwen_research_only") is True,
                      "Qwen 2.1 只允许明示的研究镜头路线；不会用旧 Qwen 默认图代替主力模型")
            if (project.get("character_ref_image") or (root / "character_ref.png").is_file()
                    or project.get("character_anchor")) and shot.get("no_anchor") is not True:
                _need(any(item.get("asset_id") in (shot.get("cast") or []) for item in asset_plan.get("refs", [])),
                      "旧全局定妆/人物锚点不会隐式使用；请登记批准的角色参考并明确 cast，空镜用 no_anchor:true")
        _qwen_groups(graph)
        # Custom sampling is restricted to the reviewed, SHA-pinned six-step recipes.
        from ai_studio.core.project.director_workflows import pruna_registrations
        recipe = pruna_registrations().get(wid)
        pruna = recipe is not None
        if pruna:
            _need(st.get("workflow") == wid,
                  "Pruna Qwen requires an explicit research workflow")
            _need(wf == recipe, "Pruna Qwen requires the original six-step graph and bindings")
        classes = _graph_checks(graph, out, binds, assets, pruna=pruna)
        masked_repair = out["media_type"] == "image" and {"source", "mask"} <= assets.keys()
        sizes = {}
        for label, record in assets.items():
            asset_data = _asset_bytes(root, record)
            if masked_repair and label in ("source", "mask"):
                sizes[label] = qwen_visual.check_repair_input(asset_data, label)
            elif _image_contracts is not None and out["media_type"] == "image":
                with Image.open(io.BytesIO(asset_data)) as image:
                    sizes[label] = display_size(image)
        if masked_repair:
            _need(sizes["source"] == sizes["mask"], "masked repair source and mask dimensions must match")
        for label, loc in binds.items():
            if label not in assets and not (out["media_type"] == "image" and label == "negative_prompt"):
                fields = graph[loc["node"]]["inputs"]
                fields[loc["input"]] = _scalar(label, project, shot, st, plan["timing"], fields[loc["input"]])
        if out["media_type"] == "image":
            apply_still_prompts(graph, binds, project, shot, st, turbo=pruna or is_z_image_graph(graph) or is_krea_graph(graph))
        camera_suffix = ""
        if camera is not None:
            camera_suffix = still_direction(st["camera"]) if out["media_type"] == "image" else ""
            plan["director_camera"] = {"camera": camera, "mode": "review_only", "approved_prompt": None}
        continuity_suffix = still_continuity(continuity) if continuity is not None else ""
        if camera_suffix or continuity_suffix:
            loc = _obj(binds.get("prompt"), "director still prompt binding")
            nid, field = loc["node"], loc["input"]
            cls = graph[nid]["class_type"]
            _need((cls, field) in {("TextEncodeQwenImage21", "prompt"), ("CLIPTextEncode", "text")},
                  "director still prompt must bind a supported positive text encoder")
            samplers = [n["inputs"] for n in graph.values() if n["class_type"] in {"KSampler", "KSamplerAdvanced", "SamplerCustom"}]
            _need(samplers and all(s.get("positive") == [nid, 0] for s in samplers),
                  "director still prompt must drive positive sampling")
            _need(all(_independent_camera_negative(graph, s.get("negative"), nid) for s in samplers),
                  "director still prompt requires independent negative conditioning (direct Qwen output 1 "
                  "or separate CLIPTextEncode output 0)")
            graph[nid]["inputs"][field] += "\n" + "\n".join(filter(None, (camera_suffix, continuity_suffix)))
        prove_refs = task_gate is not None and bool(task_gate.get("reference_task_ids"))
        qwen_visual.configure(graph, binds, assets, out, continuity=continuity is not None,
                              require_all_refs=prove_refs or pruna, pruna=pruna)
        if prove_refs:
            prompt = binds["prompt"]
            plan["asset_task_gate"]["approved_reference_prompt"] = graph[prompt["node"]]["inputs"][prompt["input"]]
        if camera_suffix:
            plan["director_camera"].update(mode="still_prompt", approved_prompt=graph[nid]["inputs"][field])
        if continuity is not None:
            prompt = binds["prompt"]
            plan["continuity"] = {"reference_status": "bound",
                                  "approved_prompt": graph[prompt["node"]]["inputs"][prompt["input"]]}
        # Recheck the actual populated strength and sampling interval, not only template defaults.
        validate_krea_graph(graph, out, binds, assets)
        validate_control_graph(graph, out, binds, assets)
        validate_control_canvas(graph, assets, out)
        plan.update(media_type=out["media_type"], workflow_type=out["media_type"],
                    workflow_version=version, workflow_sha256=pin, required_nodes=classes, estimate=_estimate(wf))
        plan["route_id"] = _canonical({"schema_version": 1, "shot_id": sid, "category": category, "workflow_id": wid,
                                       "workflow": wf, "graph": graph, "assets": assets, "timing": plan["timing"],
                                       **({"director_camera": camera} if camera is not None else {}),
                                       **({"continuity": continuity} if continuity is not None else {}),
                                       **({"asset_task_gate": task_gate} if task_gate is not None else {}),
                                       **({"production_flow": flow_evidence} if flow_evidence is not None else {})})
        if capabilities is not None:
            plan["capability_status"] = "incompatible"
            _live_checks(capabilities, graph)
            plan.update(capability_status="checked", verified_nodes=classes)
        if _image_contracts is not None and out["media_type"] == "image":
            _image_contracts[sid] = {"stage": "candidate", "canvas": expected_canvas(graph, out, binds, sizes)}
            if masked_repair:
                _image_contracts[sid]["repair"] = (assets["source"], assets["mask"])
        plan["status"] = "ready"
        return plan, (root, graph, binds, assets, out)
    except _ERRORS as exc:
        plan["blocked_reasons"].append(str(exc))
        return plan, None


def plan_route(project, shot, project_dir, asset_plan, capabilities=None, *, _flow_snapshot=None,
               _image_contracts=None, _asset_snapshot=None, _director_snapshot=None):
    """Deterministic plan. Without a supplied /object_info snapshot capabilities remain unchecked."""
    return _prepare(project, shot, project_dir, asset_plan, capabilities, _flow_snapshot=_flow_snapshot,
                    _image_contracts=_image_contracts, _asset_snapshot=_asset_snapshot,
                    _director_snapshot=_director_snapshot)[0]


def execute_route(project, shot, project_dir, asset_plan, *, client=None, expected_route_id=None, asset_namespace=None):
    """Render one candidate using the approved route; never retry a POST or overwrite an existing take."""
    result = {"schema_version": 1, "status": "blocked", "shot_id": shot.get("shot_id") if isinstance(shot, dict) else None,
              "workflow_id": None, "route_id": None, "job_id": None, "prompt_id": None,
              "render_id": None, "attempts": 0, "blocked_reasons": []}
    started = time.monotonic()
    try:
        contracts = {}
        offline, compiled = _prepare(project, shot, project_dir, asset_plan, None, _image_contracts=contracts)
        result.update(workflow_id=offline["workflow_id"], route_id=offline["route_id"])
        _need(compiled is not None, "; ".join(offline["blocked_reasons"]))
        _need(expected_route_id is None or offline["route_id"] == expected_route_id,
              "route differs from approved plan; re-plan before rendering")
        root, graph, binds, assets, out = compiled
        _need(graph is not None, "本镜需要经过同一导演审批的严格音频 Pika take；不能用静音路线代替")

        def revalidate_reviewed_inputs():
            # The direct API may wait on client IO; a prior plan or frozen
            # upload snapshot is not evidence that a lock is still approved.
            if "asset_task_gate" in offline or "production_flow" in offline:
                from ai_studio.core.asset_tasks.gate import load_project
                _, on_disk, _ = load_project(root)
                _need(on_disk == project, "asset/flow project changed on disk; re-plan and approve")
            if "continuity" in offline or "asset_task_gate" in offline or "production_flow" in offline:
                current, checked = _prepare(project, shot, project_dir, asset_plan, None)
                _need(checked is not None, "reviewed input revalidation failed: " + "; ".join(current["blocked_reasons"]))
                _need(current["route_id"] == offline["route_id"],
                      "reviewed input route changed during dispatch; re-plan and approve")

        base = _candidate_base(root, result["shot_id"], asset_namespace)
        _need(asset_namespace is None or out["media_type"]=="image", "asset tasks only allow still-image workflows")
        api = client if client is not None else LocalVisualClient()
        # Check once on each dispatch; a plan made on another host/earlier run
        # is never proof of available models, accepted inputs or node classes.
        if offline.get("render_mode") in ("h3-director-i2v", "h3-director-fl2va"):
            from .director_video import live_checks
            live_checks(api.capabilities(), graph)
        else:
            _live_checks(api.capabilities(), graph)
        if client is None:
            api.preflight_runtime(graph)
        render_id = uuid.uuid4().hex
        result.update(render_id=render_id, workflow_sha256=offline["workflow_sha256"],
                      workflow_version=offline["workflow_version"], verified_nodes=offline["required_nodes"],
                      capability_status="checked", timing=offline["timing"], estimate=offline["estimate"])
        # Freeze approved bytes and validate all of them before the *first* upload.
        # Distinct random filenames avoid conflicts with existing ComfyUI inputs.
        with tempfile.TemporaryDirectory(prefix="visual-job-") as tmp:
            staged = {}
            for label, record in assets.items():
                suffix = _asset_path(root, record).suffix.lower()
                path = Path(tmp) / f"{render_id}_{label}{suffix}"
                path.write_bytes(_asset_bytes(root, record))
                staged[label] = path
            revalidate_reviewed_inputs()
            for label, path in staged.items():
                name = api.upload_image(path)
                _need(isinstance(name, str) and _relative(name).name == name and "[" not in name and "]" not in name,
                      "invalid uploaded image name")
                loc = binds[label]
                graph[loc["node"]]["inputs"][loc["input"]] = name
            output_inputs = graph[out["node"]]["inputs"]
            if "filename_prefix" in output_inputs:
                output_inputs["filename_prefix"] = "production_" + render_id
            _qwen_wire(graph)
            revalidate_reviewed_inputs()
            result.update(status="failed", attempts=1)  # once submission starts a job may exist, even on timeout
            job = _text(api.submit(graph), "ComfyUI prompt_id")
            result.update(job_id=job, prompt_id=job)
            _need(re.fullmatch(r"[\w-]{1,128}", job) is not None, "invalid ComfyUI prompt_id")
            hist = _obj(api.wait(job), "job history")
            state = _obj(hist.get("status", {}), "job status")
            _need(state.get("status_str") in (None, "success") and state.get("completed", True) is True,
                  "workflow failed or not completed")
            outputs = _obj(hist.get("outputs"), "history.outputs")
            entries = _obj(outputs.get(out["node"]), "history output node").get(out["key"])
            _need(isinstance(entries, list) and len(entries) == 1, "expected exactly one candidate from declared output")
            entry = entries[0]
            kind = out["media_type"]
            suffix = _output_entry(entry, kind)
            data = api.read_output(entry)
            _need(isinstance(data, bytes) and 0 < len(data) <= _MAX_OUTPUT, "invalid candidate bytes or size")
            if kind == "image":
                _need(len(data) <= _MAX_IMAGE, "candidate exceeds still image size limit")
                actual = _check_image(data, suffix)
                contract = contracts[result["shot_id"]]
                require_canvas(actual, contract["canvas"])
                result["canvas_verification"] = {"actual": list(actual), "expected": contract["canvas"],
                                                 "status": "verified" if contract["canvas"] else "unproven"}
                if "repair" in contract:
                    qwen_visual.verify_repair_pixels(data, staged["source"], staged["mask"])
            else:
                staged_video = Path(tmp) / ("candidate" + suffix)
                staged_video.write_bytes(data)
                _silent_video(staged_video, suffix)
            base = _candidate_base(root, result["shot_id"], asset_namespace)
            revalidate_reviewed_inputs()
            folder = base / render_id
            folder.mkdir(parents=True, exist_ok=False)
            target = folder / ("candidate" + suffix)
            with target.open("xb") as handle:
                handle.write(data)
            result.update(status="rendered", path=target.relative_to(root).as_posix(), sha256=_digest(data),
                          kind=kind, media_type=kind, size_bytes=len(data))
    except comfy_client.ComfyRuntimeDependencyError as exc:
        result.update(status="blocked", attempts=0, runtime_preflight=exc.code)
        result["blocked_reasons"].append(str(exc))
    except _ERRORS as exc:
        result["blocked_reasons"].append(str(exc))
    elapsed = round(time.monotonic() - started, 6)
    result.update(wall_seconds=elapsed, elapsed_seconds=elapsed)
    return result
