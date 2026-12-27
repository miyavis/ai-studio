"""Immutable dispatch checkpoints for non-repeatable local ComfyUI jobs.

A submission intent is written before POST and a job ID immediately after.
A missing response must never be treated as a definite backend failure.
"""
from __future__ import annotations

import re

from ai_studio.core.asset_tasks.ledger import storage
from ai_studio.core.asset_tasks.ledger.submission import job_id
from . import routing


def _write(root, prefix, name, record, guard=None):
    storage.publish(root, f"{prefix}/{name}.json",
                    storage.encoded({"record": record, "sha256": storage.sha(storage.encoded(record))}),
                    guard=guard)


def _read(root, prefix, name):
    try:
        value = storage.document(root, f"{prefix}/{name}.json")
    except FileNotFoundError:
        return None
    rec = value.get("record")
    storage.fail(isinstance(rec, dict) and set(value) == {"record", "sha256"}
                 and value["sha256"] == storage.sha(storage.encoded(rec)), "dispatch checkpoint checksum mismatch")
    return rec


def read_dispatch(root, prefix, start):
    intent = _read(root, prefix, "dispatch")
    accepted = _read(root, prefix, "submitted")
    if intent is None:
        storage.fail(accepted is None, "submission missing corresponding dispatch")
        return None, None
    storage.fail(set(intent) == {"start_sha256", "output_node", "output_prefix", "graph_sha256", "media_type", "output_key"}
                 and intent["start_sha256"] == storage.sha(storage.encoded(start))
                 and isinstance(intent["output_node"], str) and 0 < len(intent["output_node"]) <= 128
                 and intent["media_type"] in {"image", "video"}
                 and isinstance(intent["output_key"], str)
                 and re.fullmatch(r"production_[0-9a-f]{32}", intent["output_prefix"]),
                 "dispatch checkpoint does not match its start")
    storage.ident(intent["graph_sha256"], 64, "submitted graph SHA-256")
    if accepted is not None:
        storage.fail(accepted == intent | {"job_id": job_id(accepted.get("job_id"))},
                     "submission checkpoint does not match dispatch")
    return intent, accepted


class DispatchClient:
    """Wrap a local client and guard both dispatch and output receipt."""
    def __init__(self, api, root, prefix, start, output, guard):
        self.api, self.root, self.prefix, self.start = api, root, prefix, start
        self.output, self.guard = output, guard
        self.intent = None
        self.verified_entry = None
        self.terminal_error = False

    def capabilities(self):
        return self.api.capabilities()

    def upload_image(self, path):
        self.guard()
        return self.api.upload_image(path)

    def submit(self, graph):
        self.guard()
        node = self.output["node"]
        kind = self.output["media_type"]
        output_prefix = graph[node]["inputs"].get("filename_prefix")
        storage.fail(graph[node]["class_type"] == ("SaveImage" if kind == "image" else "SaveVideo")
                     and isinstance(output_prefix, str) and re.fullmatch(r"production_[0-9a-f]{32}", output_prefix),
                     "unexpected durable output node or prefix")
        self.intent = {"start_sha256": storage.sha(storage.encoded(self.start)),
                       "graph_sha256": storage.sha(storage.encoded(graph)),
                       "output_node": node, "output_prefix": output_prefix,
                       "media_type": kind, "output_key": self.output["key"]}
        _write(self.root, self.prefix, "dispatch", self.intent, self.guard)
        job = self.api.submit(graph)
        # Keep the accepted ID even if approval changed during the HTTP call.
        _write(self.root, self.prefix, "submitted", self.intent | {"job_id": job_id(job)})
        return job

    def wait(self, job):
        history=self.api.wait(job)
        _,receipt=read_dispatch(self.root,self.prefix,self.start)
        storage.fail(receipt is not None and receipt["job_id"]==job, "missing exact accepted job")
        state=history_state(history,receipt)
        if state.get("status_str")=="error":
            self.terminal_error=True
        else:
            storage.fail(state.get("status_str")=="success" and state.get("completed") is True,
                         "ComfyUI has not confirmed successful completion")
            self.verified_entry,_=history_entry(history,receipt)
        return history

    def read_output(self, entry):
        storage.fail(self.verified_entry is not None and entry==self.verified_entry,
                     "output differs from verified job history")
        self.guard()
        data = self.api.read_output(entry)
        self.guard()
        return data


class HistoryClient(routing.LocalVisualClient):
    def lookup(self, job):
        job = job_id(job)
        c = routing.comfy_client
        response = c._get_json(c.endpoint() + "/history/" + job, timeout=10,
                               operation="Recover local visual job", retries=0)
        storage.fail(isinstance(response, dict) and set(response) <= {job}, "unexpected job history response")
        return response.get(job)


def _failed_pika_numeric_identity(history, receipt):
    """Recognize the exact original Sage-failed Pika graph after backend FLOAT coercion.

    This is terminal-error recovery only: never accept a successful output or
    change any receipt. All four known inputs must be the exact normalized
    float values, then the entire reconstructed original graph must hash to
    the durable submitted graph, with all other fields untouched.
    """
    from copy import deepcopy
    try:
        state = history["status"]
        if (receipt["media_type"] != "video" or receipt["output_node"] != "7"
                or state["status_str"] != "error" or history["outputs"] != {}):
            return False
        messages = state.get("messages", [])
        if not any(isinstance(row, list) and len(row) == 2 and row[0] == "execution_error"
                   and isinstance(row[1], dict) and row[1].get("prompt_id") == receipt["job_id"]
                   and row[1].get("node_id") == "16"
                   and row[1].get("node_type") == "MiniMaxH3MemoryEfficientSageAttentionPatch"
                   for row in messages):
            return False
        graph = deepcopy(history["prompt"][2])
        if (graph["12"]["class_type"] != "MiniMaxH3Director"
                or graph["25"]["class_type"] != "LoraLoaderModelOnly"
                or graph["16"]["class_type"] != "MiniMaxH3MemoryEfficientSageAttentionPatch"):
            return False
        for node, name, expected in (("12", "frame_rate", 24), ("12", "shift_audio", 3),
                                     ("12", "shift_video", 12), ("25", "strength_model", 1)):
            value = graph[node]["inputs"][name]
            if type(value) is not float or value != expected:
                return False
            graph[node]["inputs"][name] = expected
        return storage.sha(storage.encoded(graph)) == receipt["graph_sha256"]
    except (KeyError, TypeError, ValueError, IndexError, AttributeError):
        return False


def history_state(history, receipt):
    prompt = history.get("prompt") if isinstance(history, dict) else None
    storage.fail(isinstance(prompt, list) and len(prompt) >= 3 and prompt[1] == receipt["job_id"]
                 and isinstance(prompt[2], dict)
                 and (storage.sha(storage.encoded(prompt[2])) == receipt["graph_sha256"]
                      or _failed_pika_numeric_identity(history, receipt)),
                 "ComfyUI history does not prove the original graph and job ID")
    node = prompt[2].get(receipt["output_node"])
    storage.fail(isinstance(node, dict)
                 and node.get("class_type") == ("SaveImage" if receipt["media_type"] == "image" else "SaveVideo")
                 and node.get("inputs", {}).get("filename_prefix") == receipt["output_prefix"],
                 "history lacks approved output node and prefix")
    state = history.get("status")
    storage.fail(isinstance(state, dict), "history lacks job status")
    return state


def history_entry(history, receipt):
    outputs = history.get("outputs")
    node = outputs.get(receipt["output_node"]) if isinstance(outputs, dict) else None
    entries = node.get(receipt["output_key"]) if isinstance(node, dict) else None
    storage.fail(isinstance(entries, list) and len(entries) == 1, "expected exactly one declared output")
    entry = entries[0]
    kind = receipt["media_type"]
    suffix = routing._output_entry(entry, kind)
    storage.fail(entry.get("subfolder", "") == "" and
                 re.fullmatch(re.escape(receipt["output_prefix"]) + r"_[0-9]+_?" + re.escape(suffix),
                              entry["filename"]), "output does not match original job prefix")
    return entry,suffix


def history_output(api, history, receipt):
    entry,suffix=history_entry(history,receipt)
    kind=receipt["media_type"]
    if hasattr(api, "prefix"):
        api.prefix = receipt["output_prefix"]
    data = api.read_output(entry)
    storage.fail(isinstance(data, bytes) and 0 < len(data) <=
                 (routing._MAX_IMAGE if kind == "image" else routing._MAX_OUTPUT), "invalid recovered output bytes")
    return data, suffix


def unresolved(root, prefix, start):
    """Inspect only immutable checkpoint files; old interrupted attempts are uncertain."""
    intent, submitted = read_dispatch(root, prefix, start)
    if submitted:
        return start | {"status": "submitted", "job_id": submitted["job_id"],
                        "next_step": "recover the original attempt; no new POST"}
    if intent or "submission_protocol" not in start:
        return start | {"status": "unconfirmed",
                        "next_step": "verify the local queue/history/output manually; no new POST"}
    # An interrupted new-style process that never wrote dispatch did not POST.
    return start | {"status": "interrupted_before_dispatch",
                    "next_step": "safe to start a fresh attempt"}


def save_result(root, prefix, result, *, guard=None):
    storage.publish(root, prefix + "/result.json",
                    storage.encoded({"receipt": result, "sha256": storage.sha(storage.encoded(result))}),
                    guard=guard)


def validate_terminal(root, prefix, start, result, *, is_shot=False):
    """New protocol terminal records require their actual accepted dispatch proof."""
    if start.get("submission_protocol") == 2:
        storage.fail(is_shot and result.get("status") == "rendered", "invalid director take import")
        pin = start.get("take_import")
        storage.fail(isinstance(pin, dict) and set(pin) == {"take_plan_id", "source_job_id", "source_video_sha256"},
                     "strict take import lacks provenance")
        storage.ident(pin["take_plan_id"], 64, "take_plan_id")
        storage.ident(pin["source_video_sha256"], 64, "source_video_sha256")
        storage.fail(bool(re.fullmatch(r"[A-Za-z0-9_-]{1,96}", pin["source_job_id"])),
                     "invalid source job in take import")
        identity = {"plan_id": start["plan_id"], "shot_id": start["shot_id"], "route_id": start["route_id"], "take": pin}
        from .pipeline import _bytes
        ident = storage.sha(_bytes(identity))[:32]
        storage.fail(start["attempt_id"] == result.get("render_id") == ident
                     and result.get("workflow_id") == "pika-dialogue-take"
                     and result.get("artifact", {}).get("kind") == "video",
                     "strict take import does not match sealed plan/route/history")
        return
    if start.get("submission_protocol")!=1:
        return
    status=result.get("status")
    if status=="abandoned" and result.get("acknowledged_job_id"):
        _,accepted=read_dispatch(root,prefix,start)
        storage.fail(accepted is not None and result["acknowledged_job_id"]==accepted["job_id"]
                     and result.get("observed_remote_state") in ("success","error"),
                     "prior-job acknowledgement lacks matching submission evidence")
        return
    if status!="rendered" and not (status=="failed" and result.get("job_id")):
        return
    _,accepted=read_dispatch(root,prefix,start)
    storage.fail(accepted is not None and result.get("job_id")==accepted["job_id"]
                 and result.get("prompt_id",accepted["job_id"])==accepted["job_id"],
                 "terminal job is missing matching durable submission evidence")
    if is_shot and status=="rendered":
        original=accepted["output_prefix"][len("production_"):]
        recovered=storage.sha(storage.encoded({"recover":start["attempt_id"],"prefix":accepted["output_prefix"]}))[:32]
        storage.fail(result.get("render_id") in (original,recovered)
                     and result.get("artifact",{}).get("kind")==accepted["media_type"],
                     "terminal shot candidate does not belong to the accepted job")
