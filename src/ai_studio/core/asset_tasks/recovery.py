"""Explicit read-only ComfyUI lookup and local publication for an already-paid attempt."""
from __future__ import annotations

from ai_studio.core.production import routing
from .ledger import lifecycle, storage, submission


class LocalHistoryClient(routing.LocalVisualClient):
    def lookup(self, job):
        # No queue search, uploads, client-ID guessing, capabilities query or POST.
        job = submission.job_id(job)
        c = routing.comfy_client
        response = c._get_json(c.COMFY_URL + "/history/" + job, timeout=10,
                               operation="Recover asset ComfyUI history", retries=0)
        storage.fail(isinstance(response, dict) and set(response) <= {job},
                     "unexpected ComfyUI history response")
        return response.get(job)


def _history(history, receipt):
    # ComfyUI's tuple is [queue_number, prompt_id, submitted_graph, ...].
    # Check both identifiers: remote history can be stale after a server restart.
    prompt = history.get("prompt") if isinstance(history, dict) else None
    storage.fail(isinstance(prompt, list) and len(prompt) >= 3 and prompt[1] == receipt["job_id"]
                 and isinstance(prompt[2], dict)
                 and storage.sha(storage.encoded(prompt[2])) == receipt["graph_sha256"],
                 "remote history does not prove the submitted job and exact graph")
    node = prompt[2].get(receipt["output_node"])
    storage.fail(isinstance(node, dict) and node.get("class_type") == "SaveImage"
                 and node.get("inputs", {}).get("filename_prefix") == receipt["output_prefix"],
                 "remote history lacks the approved output node/prefix")
    state = history.get("status")
    storage.fail(isinstance(state, dict), "missing remote job status")
    return state


def recover_asset(project_dir, task_id, attempt_id, render_plan_id, *, client=None):
    from .render import _blocked, _context

    try:
        storage.ident(render_plan_id, 64, "asset render plan ID")
        storage.ident(attempt_id, 32, "asset attempt_id")
        root, task, plan, virtual, _, _ = _context(project_dir, task_id)
        task = lifecycle.task_record(task)
        effect = submission.effect_id(plan)
        def current():
            storage.fail(submission.effect_id(_context(root, task_id)[2]) == effect,
                         "asset plan or dependency approval changed during recovery")

        with storage.claim(root,lifecycle.base(task),create=False) as acquired:
            storage.fail(acquired, "asset task is busy; recovery cannot race a render")
            prefix, start = lifecycle._start(root,task,attempt_id)
            storage.fail(start.get("render_plan_id") == render_plan_id
                         and submission.matches_effect(start,plan["render_plan_id"],effect)
                         and start.get("canvas") == plan["canvas"]
                         and start["route_id"] == plan["route"]["route_id"]
                         and start["dependency_pins"] == plan["dependency_pins"], "attempt belongs to another plan")
            _, rec = submission.read(root,prefix,start)
            storage.fail(rec is not None, "no confirmed ComfyUI submission for this attempt; do not resubmit")
            workflow = virtual["production"]["workflows"][plan["route"]["workflow_id"]]
            storage.fail(rec["output_node"] == workflow["output"]["node"], "wrong asset output node")
            row = lifecycle.attempt(root,task,attempt_id,verify_image=True)
            current()
            if row["status"] in {"candidate","failed"}:
                return row
            api = LocalHistoryClient() if client is None else client
            history = api.lookup(rec["job_id"])
            current()
            if history is None:
                return {**row, "note":"job not found in history yet; no render submitted"}
            state = _history(history,rec)
            if state.get("status_str") == "error":
                return lifecycle.finish_attempt(root,task,attempt_id,error="ComfyUI reported a terminal execution error",
                                                job_id=rec["job_id"],validate_current=current)
            storage.fail(state.get("status_str") == "success" and state.get("completed") is True,
                         "ComfyUI has not confirmed successful completion")
            outputs = history.get("outputs")
            node = outputs.get(rec["output_node"]) if isinstance(outputs,dict) else None
            entries = node.get("images") if isinstance(node,dict) else None
            storage.fail(isinstance(entries,list) and len(entries) == 1, "expected exactly one declared asset output")
            entry = entries[0]
            suffix = routing._output_entry(entry,"image")
            submission.entry_matches(entry,rec["output_prefix"])
            if isinstance(api, routing.LocalVisualClient):
                api.prefix = rec["output_prefix"]
            current()
            data = api.read_output(entry)
            storage.fail(isinstance(data,bytes) and 0 < len(data) <= storage._IMAGE_LIMIT,
                         "invalid recovered asset bytes")
            pixels = storage.image_metadata(data, suffix)
            storage.fail(all(pixels[k] == v for k,v in plan["canvas"].items()),
                         "recovered image dimensions differ from approved asset canvas")
            # Normal routing opens candidate.png exclusively and can leave a
            # partial file after an interrupted disk write. Recovery stages in
            # its own immutable subdirectory tied to the same exact render ID.
            path = (lifecycle.base(task) + "/renders/" + rec["output_prefix"][len("production_"):]
                    + "/recovered/candidate" + suffix)
            artifact = {"path":path,"sha256":storage.sha(data)}
            # Immutable publish also handles interruption after this file was first staged.
            storage.publish(root,path,data,guard=current)
            return lifecycle.finish_attempt(root,task,attempt_id,artifact=artifact,job_id=rec["job_id"],
                                            validate_current=current)
    except routing._ERRORS as exc:
        return _blocked(task_id,exc)
