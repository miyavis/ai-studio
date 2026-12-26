"""Append-only, project-local runner reservations (not production receipts)."""
from __future__ import annotations

from ai_studio.core.asset_tasks.ledger import storage

BASE = "output/runner"
MAX_EVENTS = 20000


def prefix(run_id):
    return f"{BASE}/{storage.ident(run_id, 32, 'runner run ID')}"


def events(root, run_id):
    base = prefix(run_id)
    directory = storage.directory(root, base + "/events")
    if not directory.exists():
        return []
    paths = sorted(directory.iterdir(), key=lambda p: p.name)
    if len(paths) > MAX_EVENTS:
        raise ValueError("runner ledger event limit exceeded")
    result = []
    for i, p in enumerate(paths):
        if p.name != f"{i:06d}.json":
            raise ValueError("runner ledger sequence is invalid")
        event = storage.document(root, f"{base}/events/{p.name}")
        if (event["seq"] != i or event["run_id"] != run_id or
                event["previous"] != (storage.sha(storage.encoded(result[-1])) if result else None)):
            raise ValueError("runner ledger chain is invalid")
        if event["kind"] not in {"reserve","result"} or (event["kind"]=="reserve")!=(i%2==0):
            raise ValueError("runner ledger reservation/result alternation invalid")
        if event["kind"]=="result" and event.get("reservation")!=i-1:
            raise ValueError("runner result is not bound to its original reservation")
        result.append(event)
    return result


def append(root, run_id, rows, data):
    if len(rows) >= MAX_EVENTS:
        raise ValueError("runner ledger event limit exceeded")
    event = {"seq": len(rows), "run_id": run_id,
             "previous": storage.sha(storage.encoded(rows[-1])) if rows else None, **data}
    storage.publish(root, f"{prefix(run_id)}/events/{len(rows):06d}.json", storage.encoded(event))
    rows.append(event)


def reserve_count(rows, subject=None):
    return sum(e["kind"] == "reserve" and e["job"] and
               (subject is None or e.get("subject") == subject) for e in rows)


def unresolved(rows):
    if rows and rows[-1]["kind"] == "reserve":
        return rows[-1]
    return None
