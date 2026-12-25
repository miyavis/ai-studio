"""Two immutable checkpoints straddling the single non-repeatable ComfyUI POST."""
from __future__ import annotations

import re

from . import storage


def canvas(value):
    storage.fail(isinstance(value, dict) and set(value) == {"width", "height"}
                 and all(type(n) is int and 1 <= n <= 2048 for n in value.values()),
                 "invalid approved asset canvas")
    return value


def effect_id(plan):
    """Fingerprint the actual approved render; only the retry policy is excluded."""
    return storage.sha(storage.encoded({k:v for k,v in plan.items() if k not in
                                        {"max_attempts", "render_plan_id"}}))


def matches_effect(row, render_plan_id, render_effect_id):
    # Pre-release receipts without an effect hash cannot cross a policy edit:
    # only the exact original plan ID can establish the same approved effect.
    return (row["render_effect_id"] == render_effect_id if "render_effect_id" in row
            else row.get("render_plan_id") == render_plan_id)


def job_id(value):
    storage.fail(isinstance(value, str) and re.fullmatch(r"[A-Za-z0-9_-]{1,128}", value),
                 "invalid ComfyUI prompt_id")
    return value


def _save(root, prefix, name, record, *, guard=None):
    envelope = {"record": record, "sha256": storage.sha(storage.encoded(record))}
    storage.publish(root, prefix + "/" + name + ".json", storage.encoded(envelope), guard=guard)


def _load(root, prefix, name):
    try:
        value = storage.document(root, prefix + "/" + name + ".json")
    except FileNotFoundError:
        return None
    rec = value.get("record")
    storage.fail(isinstance(rec, dict) and set(value) == {"record", "sha256"}
                 and storage.sha(storage.encoded(rec)) == value["sha256"],
                 "asset submission receipt checksum mismatch")
    return rec


def _binding(start):
    effect = {"render_effect_id":start["render_effect_id"]} if "render_effect_id" in start else {}
    return {**effect, "task_id": start["task"]["task_id"], "fingerprint": start["task"]["fingerprint"],
            "attempt_id": start["attempt_id"], "render_plan_id": start["render_plan_id"],
            "route_id": start["route_id"], "canvas": start["canvas"],
            "dependency_pins": start["dependency_pins"], "start_sha256": storage.sha(storage.encoded(start))}


def before_post(root, prefix, start, graph, out_node, guard):
    storage.fail(graph[out_node]["class_type"] == "SaveImage", "asset must use declared SaveImage output")
    name = graph[out_node]["inputs"].get("filename_prefix")
    storage.fail(isinstance(name, str) and re.fullmatch(r"production_[0-9a-f]{32}", name),
                 "unexpected asset output prefix")
    intent = {**_binding(start), "output_node": out_node, "output_prefix": name,
              "graph_sha256": storage.sha(storage.encoded(graph))}
    _save(root, prefix, "dispatch", intent, guard=guard)
    return intent


def accepted(root, prefix, intent, job):
    # Persist receipt even if project authorization changed DURING the HTTP POST:
    # saving a remote identifier is not permission to fetch/publish the image.
    _save(root, prefix, "submitted", {**intent, "job_id": job_id(job)})


def read(root, prefix, start):
    intent = _load(root, prefix, "dispatch")
    submitted = _load(root, prefix, "submitted")
    if intent is None:
        storage.fail(submitted is None, "asset submission without matching dispatch intent")
        return None, None
    expected = _binding(start)
    storage.fail(set(intent) == set(expected) | {"output_node", "output_prefix", "graph_sha256"}
                 and all(intent[k] == v for k, v in expected.items())
                 and isinstance(intent["output_node"], str) and 0 < len(intent["output_node"]) <= 128
                 and isinstance(intent["output_prefix"], str)
                 and re.fullmatch(r"production_[0-9a-f]{32}", intent["output_prefix"]),
                 "asset dispatch receipt does not match its start")
    storage.ident(intent["graph_sha256"], 64, "submitted graph SHA-256")
    if submitted is not None:
        storage.fail(submitted == {**intent, "job_id": job_id(submitted.get("job_id"))},
                     "asset submission does not match its dispatch")
    return intent, submitted


def entry_matches(entry, output_prefix):
    storage.fail(isinstance(entry, dict) and entry.get("subfolder", "") == ""
                 and isinstance(entry.get("filename"), str)
                 and re.fullmatch(re.escape(output_prefix) + r"_[0-9]+_?\.(?:png|jpe?g|webp)",
                                  entry["filename"], flags=re.ASCII | re.IGNORECASE)
                 and entry["filename"].startswith(output_prefix + "_"),
                 "output does not match this asset job prefix")
