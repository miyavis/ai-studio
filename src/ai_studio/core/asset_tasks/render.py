"""Prepare and explicitly dispatch one local, still-image asset candidate.

Asset reference approvals come from the current registry and dependency gate.
The existing visual router owns ComfyUI dispatch; the shot representation here
is private and is never written to the real project's shot namespace.
"""
from __future__ import annotations

import json
import re
from pathlib import PurePosixPath

from ai_studio.core.production import routing
from ai_studio.core.production.pipeline import _ApprovedClient
from .dag import plan_asset_dag
from .ledger import lifecycle, storage, submission
from .recovery import recover_asset


_MAX_ATTEMPTS = 3
_ROLE = {"character": "identity", "expression": "identity", "wardrobe": "wardrobe",
         "scene": "scene", "prop": "prop", "style": "style"}


class _AssetClient(_ApprovedClient):
    def __init__(self, client, validate, validate_effect, root, attempt, out_node):
        super().__init__(client, validate)
        self.root, self.attempt, self.out_node = root, attempt, out_node
        self.prefix = lifecycle._attempt_root(attempt["task"], attempt["attempt_id"])
        self.intent = None
        self._validate_effect = validate_effect

    def submit(self, graph):
        self.intent = submission.before_post(self.root, self.prefix, self.attempt, graph,
                                             self.out_node, self._validate)
        job = super().submit(graph)
        submission.accepted(self.root, self.prefix, self.intent, job)
        return job

    def read_output(self, entry):
        # A budget-only edit cannot cancel an already accepted job.
        self._validate_effect()
        submission.entry_matches(entry, self.intent["output_prefix"])
        data = super().read_output(entry)
        self._validate_effect()
        return data


def _find_task(rows, task_id):
    task = next((row for row in rows if row["task_id"] == task_id), None)
    storage.fail(task is not None, "unknown asset task; run asset-plan")
    return task


def _template(root, workflow, pin):
    data = storage.bounded(root, workflow["path"], 2 << 20)
    storage.fail(storage.sha(data) == pin and workflow["sha256"].lower() == pin,
                 "asset workflow file no longer matches its registered SHA-256")
    graph = json.loads(data.decode("utf-8-sig"), object_pairs_hook=storage._unique)
    storage.fail(isinstance(graph, dict)
                 and workflow.get("output", {}).get("media_type") == "image",
                 "asset rendering requires a registered still-image graph")
    return graph


def _requires_qwen_research(graph):
    """Identify the Qwen Image 2.1 route, not shared Qwen3VL text encoders."""
    for node in graph.values():
        if not isinstance(node, dict):
            continue
        cls = node.get("class_type")
        if cls == "TextEncodeQwenImage21":
            return True
        field = {"UNETLoader": "unet_name", "CheckpointLoaderSimple": "ckpt_name",
                 "ModelPatchLoader": "name"}.get(cls) if isinstance(cls, str) else None
        inputs = node.get("inputs")
        name = inputs.get(field) if field and isinstance(inputs, dict) else None
        if isinstance(name, str) and re.search(
                r"qwen[-_. ]*image[-_. ]*2[._-]1(?:[^0-9]|$)", name.casefold()):
            return True
    return False


def _reference_assets(root, task, specs):
    deps = task["dependencies"]
    pins = task["dependency_pins"]
    storage.fail(set(deps) == set(pins), "all current asset dependencies must be approved")
    storage.fail(len(deps) <= 16, "asset render supports at most 16 directly bound reference inputs")
    refs = []
    for i, dep_id in enumerate(deps, 1):
        dep = specs[dep_id]
        record, _, _ = storage.image(root, pins[dep_id])
        refs.append({**record, "binding": f"ref_{i}", "asset_id": dep["asset_id"],
                     "reference_role": _ROLE[dep["kind"]], **dep["variant"]})
    return {"schema_version": 1, "shot_id": 1, "status": "ready", "refs": refs,
            "binding_requirements": [ref["binding"] for ref in refs]}


def _compile(root, project, task, specs, max_attempts):
    prompt, wid = task.get("prompt"), task.get("workflow")
    storage.fail(bool(prompt and wid and task.get("workflow_sha256")),
                 "asset render requires an explicit prompt and registered image workflow")
    workflow = project["production"]["workflows"][wid]
    template = _template(root, workflow, task["workflow_sha256"])
    # The private virtual shot below intentionally lacks the real production
    # phase/flow gates. Carry the real director's explicit research restriction
    # here, before planning or dispatch, so asset tasks cannot bypass it.
    if "director" in project["production"]:
        from ai_studio.core.production.director_phase import settings
        director = settings(project)
        storage.fail(not _requires_qwen_research(template) or director.get("qwen_research_only") is True,
                     "Qwen 2.1 素材任务仅允许明确选择研究工作流并声明 production.director.qwen_research_only:true")
    reference_assets = _reference_assets(root, task, specs)
    bindings = workflow["bindings"]
    settings = {"workflow": wid, "prompt": prompt}
    for label in ("width", "height", "seed", "negative_prompt"):
        if label in bindings:
            loc = bindings[label]
            settings[label] = template[loc["node"]]["inputs"][loc["input"]]
    shot = {"shot_id": 1, "duration": 1, "production": settings}
    virtual = {"title": task["fingerprint"], "shots": [shot],
               "production": {"enabled": True, "workflows": {wid: workflow}}}
    route, compiled = routing._prepare(virtual, shot, root, reference_assets, None)
    storage.fail(compiled is not None, "; ".join(route["blocked_reasons"]) or "asset graph is blocked")

    _, graph, binds, _, output = compiled
    samplers = {"KSampler", "KSamplerAdvanced", "SamplerCustom"}
    canvases = {"EmptyLatentImage", "EmptySD3LatentImage"}
    classes = [node["class_type"] for node in graph.values()]
    storage.fail(sum(cls in samplers for cls in classes) == 1
                 and sum(cls in canvases for cls in classes) == 1
                 and not (set(classes) & {"WanImageToVideo", "WanFirstLastFrameToVideo", "CreateVideo", "SaveVideo"}),
                 "asset graph must sample one still without video nodes")

    def from_node(link, classes):
        storage.fail(isinstance(link, list) and len(link) == 2 and link[1] == 0,
                     "asset graph requires a single direct still-image sampling chain")
        node = graph[link[0]]
        storage.fail(node["class_type"] in classes,
                     "asset graph requires SaveImage / VAE decode / still sampler / empty single-image canvas")
        return node["inputs"]

    save = graph[output["node"]]
    storage.fail(save["class_type"] == "SaveImage", "asset graph must save a still image")
    decoded = from_node(save["inputs"].get("images"), {"VAEDecode", "VAEDecodeTiled"})
    sampler = from_node(decoded.get("samples"), samplers)
    latent = from_node(sampler.get("latent_image"), canvases)
    pos = binds.get("prompt", {})
    encoder, field = pos.get("node"), pos.get("input")
    storage.fail(encoder in graph and (graph[encoder]["class_type"], field) in {
        ("TextEncodeQwenImage21", "prompt"), ("CLIPTextEncode", "text"),
    } and sampler.get("positive") == [encoder, 0]
       and routing._independent_camera_negative(graph, sampler.get("negative"), encoder),
       "asset prompt must directly drive positive sampling with independent negative conditioning")
    width, height, steps = latent.get("width"), latent.get("height"), sampler.get("steps")
    if "SamplerCustom" in classes:
        steps = len(from_node(sampler.get("sigmas"), {"ManualSigmas"})["sigmas"].split(",")) - 1
    storage.fail(type(width) is int and type(height) is int and 1 <= width <= 2048 and 1 <= height <= 2048
                 and type(latent.get("batch_size")) is int and latent["batch_size"] == 1
                 and type(steps) is int and 1 <= steps <= 100,
                 "asset canvas must be a single image at most 2048x2048 and 100 sampler steps")
    plan = {"schema_version": 1, "status": "ready", "scope": "local-visual-asset-only",
            "task_id": task["task_id"], "fingerprint": task["fingerprint"],
            "dependency_pins": task["dependency_pins"], "approved_prompt": graph[encoder]["inputs"][field],
            "canvas": {"width": width, "height": height}, "steps": steps,
            "max_attempts": max_attempts, "route": route}
    plan["render_plan_id"] = storage.sha(storage.encoded(plan))
    return plan, virtual, shot, reference_assets


def _context(project_dir, task_id):
    from .gate import asset_status, load_project

    storage.ident(task_id, 64, "asset task ID")
    root, project, _ = load_project(project_dir)
    dag = plan_asset_dag(project)
    storage.fail(dag["status"] == "ready",
                 "; ".join(dag.get("blocked_reasons", ())) or "asset tasks are not enabled")
    specs = {task["task_id"]: task for task in dag["tasks"]}
    storage.fail(task_id in specs, "unknown asset task; run asset-plan")
    gate = asset_status(project, root, dag=dag, only_ids={task_id})
    task = _find_task(gate["tasks"], task_id)
    storage.fail(task["status"] != "approved", "asset is already approved; no rerender")
    storage.fail(task["status"] in {"pending", "stale"},
                 "; ".join(task.get("reasons", ())) or "asset task is blocked")
    plan, virtual, shot, refs = _compile(root, project, task, specs, dag.get("max_attempts", _MAX_ATTEMPTS))
    return root, task, plan, virtual, shot, refs


def _blocked(task_id, exc):
    return {"schema_version": 1, "status": "blocked", "task_id": task_id, "blocked_reasons": [str(exc)]}


def plan_asset_render(project_dir, task_id):
    """Read-only task-scoped plan; never contact a model or write a receipt."""
    try:
        return _context(project_dir, task_id)[2]
    except routing._ERRORS as exc:
        return _blocked(task_id, exc)


def _rendered_artifact(result, task, route_id, intent):
    storage.fail(result.get("route_id") == route_id and result.get("kind") == "image",
                 "asset output does not match the approved still-image route")
    rid = storage.ident(result.get("render_id"), 32, "render ID")
    storage.fail(intent is not None and intent["output_prefix"] == "production_" + rid,
                 "asset render ID differs from the queued graph")
    path = storage.relative(result.get("path"))
    leaf = PurePosixPath(path)
    expected = f"output/asset_tasks/{task['task_id']}/{task['fingerprint']}/renders/{rid}"
    storage.fail(leaf.parent.as_posix() == expected and leaf.stem == "candidate"
                 and leaf.suffix.lower() in {".png", ".jpg", ".jpeg", ".webp"},
                 "asset output path differs from the task-scoped render namespace")
    return {"path": path, "sha256": storage.ident(result.get("sha256"), 64, "candidate SHA-256")}


def render_asset(project_dir, task_id, render_plan_id, *, client=None):
    """After an explicit plan ID is supplied, claim and submit at most one still."""
    from .ledger import finish_attempt, reserve_attempt

    try:
        storage.ident(render_plan_id, 64, "asset render plan ID")
        root, task, plan, virtual, shot, refs = _context(project_dir, task_id)
        storage.fail(plan["render_plan_id"] == render_plan_id, "asset render plan expired; inspect and re-plan")
        route_id = plan["route"]["route_id"]
        effect = submission.effect_id(plan)

        def current():
            fresh = _context(root, task_id)[2]
            storage.fail(fresh["render_plan_id"] == render_plan_id,
                         "asset render approval changed; inspect and re-plan")

        def current_effect():
            fresh = _context(root,task_id)[2]
            storage.fail(submission.effect_id(fresh) == effect,
                         "asset render approval changed; inspect and re-plan")

        with reserve_attempt(root, task, route_id=route_id, dependency_pins=plan["dependency_pins"],
                             max_attempts=plan["max_attempts"], validate_current=current,
                             render_plan_id=render_plan_id, canvas=plan["canvas"],
                             render_effect_id=effect) as attempt:
            if attempt["status"] == "candidate":
                return attempt
            aid = attempt["attempt_id"]
            measured = {}
            guarded = None
            try:
                wid = plan["route"]["workflow_id"]
                out_node = virtual["production"]["workflows"][wid]["output"]["node"]
                guarded = _AssetClient(routing.LocalVisualClient() if client is None else client,
                                       current, current_effect, root, attempt, out_node)
                result = routing.execute_route(virtual, shot, root, refs, client=guarded,
                                               expected_route_id=route_id,
                                               asset_namespace=(task_id, task["fingerprint"]))
                measured = {k: result[k] for k in ("job_id", "wall_seconds") if result.get(k) is not None}
                storage.fail(result["status"] == "rendered",
                             "; ".join(result.get("blocked_reasons", ())) or "asset renderer failed")
                artifact = _rendered_artifact(result, task, route_id, guarded.intent)
                return finish_attempt(root, task, aid, artifact=artifact, validate_current=current_effect, **measured)
            except routing._ERRORS as exc:
                # After a dispatch intent, an HTTP, output validation, local IO or
                # publication failure cannot prove the backend failed. Consult the
                # immutable records, not local wait() return or the mutable adapter.
                pending = lifecycle.attempt(root, attempt["task"], aid,verify_image=True)
                if pending["status"] == "candidate":
                    return pending
                if pending["status"] in ("submitted", "unconfirmed"):
                    return {**pending, "note":str(exc)[:4096],
                            "next_step": ("use recover with this attempt and render_plan_id; do not resubmit"
                                          if pending["status"] == "submitted" else
                                          "inspect local ComfyUI queue/history/output; do not resend or guess a job ID. "
                                          "Review a verified manual import, or explicitly plan a new seed/recipe.")}
                return finish_attempt(root, task, aid, error=(str(exc) or "asset renderer failed")[:4096], **measured)
    except routing._ERRORS as exc:
        return _blocked(task_id, exc)
