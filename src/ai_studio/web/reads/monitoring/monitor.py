"""Read-only local telemetry. The backend's global queue is never project progress."""
from __future__ import annotations

import csv
from datetime import datetime, timezone
import http.client
import json
import math
import re
import subprocess
import threading
from time import monotonic
from urllib.parse import urlsplit

from ai_studio.core.asset_tasks.ledger import storage
from ai_studio.core.comfy import client, environment

_READ_TIMEOUT = 1.5
_QUEUE_LIMIT = 8 << 20
_STATS_LIMIT = 512 << 10
_GPU_TOOL = "nvidia-smi.exe" if client.os.name == "nt" else "nvidia-smi"
_NAME = re.compile(r"[\w .:()\[\]+@-]{1,120}\Z")
_VERSION = re.compile(r"[0-9][a-z0-9.+_-]{0,63}\Z", re.I)
_DEVICE_TYPES = {"cpu", "cuda", "xpu", "mps", "directml", "hip", "vulkan"}
_QUEUE_LOCK = threading.Lock()
_QUEUE_CACHE = {"last": -1000.0, "base": None, "summary": None, "proofs": {}}
_NO_PROGRESS = {"status": "unavailable", "reason": "没有可验证的本工程节点或采样事件"}


def _utcnow():
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def _local_get(base, route):
    limit = {"/queue": _QUEUE_LIMIT, "/system_stats": _STATS_LIMIT}.get(route)
    if not limit or not environment.loopback(base):
        raise ValueError("only loopback ComfyUI telemetry routes are allowed")
    url = urlsplit(base)
    # No proxies, redirects, or DNS resolution outside numeric loopback. A
    # configured localhost may be bound to v4 or v6, so try both on refusal.
    hosts = ("127.0.0.1", "::1") if url.hostname == "localhost" else (url.hostname,)
    connection_type = http.client.HTTPSConnection if url.scheme == "https" else http.client.HTTPConnection
    deadline = monotonic() + _READ_TIMEOUT
    for host in hosts:
        remaining = deadline - monotonic()
        if remaining <= 0:
            break
        port = url.port or (443 if url.scheme == "https" else 80)
        conn = connection_type(host, port=port, timeout=remaining)
        response = None
        try:
            # Keep the configured host for local server routing; socket remains numeric.
            conn.request("GET", route, headers={"Host": url.netloc, "Accept": "application/json",
                                               "Connection": "close"})
            response = conn.getresponse()
            if response.status != 200 or response.getheader("Content-Encoding") not in (None, "identity"):
                raise ValueError("unavailable telemetry response")
            declared = response.getheader("Content-Length")
            if declared is not None and not 0 <= int(declared) <= limit:
                raise ValueError("telemetry response too large")
            data = bytearray()
            while len(data) <= limit:
                if monotonic() >= deadline:
                    raise TimeoutError("telemetry deadline exceeded")
                part = response.read1(min(64 << 10, limit + 1 - len(data)))
                if not part:
                    break
                data.extend(part)
            if len(data) > limit or (declared is not None and len(data) != int(declared)):
                raise ValueError("telemetry response too large or truncated")
            result = json.loads(data)
            if not isinstance(result, dict):
                raise ValueError("invalid telemetry")
            return result
        except ConnectionRefusedError:
            continue
        finally:
            if response is not None:
                response.close()
            conn.close()
    raise OSError("no local telemetry connection")


def _selected_endpoint():
    # Use the configuration and the same bounded listener discovery as the
    # existing client, but with the strict transport above instead of urlopen.
    selected = client.COMFY_URL
    if (client.os.name == "nt" and not client._EXPLICIT_URL
            and not client._endpoint_selected and selected == client._DEFAULT_URL):
        selected = environment.choose_local_endpoint(environment.windows_comfy_ports(),
                                                     _probe_system)
    if not environment.loopback(selected):
        raise ValueError("only loopback ComfyUI monitoring is supported")
    return selected


def _probe_system(url):
    try:
        return _local_get(url, "/system_stats")
    except http.client.HTTPException as exc:
        raise OSError("ComfyUI telemetry unavailable") from exc


def _available_system(data):
    system = data.get("system")
    version = system.get("comfyui_version") if isinstance(system, dict) else None
    if not isinstance(version, str) or not _VERSION.fullmatch(version):
        return None
    result = {"comfyui_version": version, "devices": []}
    devices = data.get("devices")
    if isinstance(devices, list):
        for device in devices[:32]:
            if (not isinstance(device, dict) or not isinstance(device.get("type"), str)
                    or device["type"] not in _DEVICE_TYPES):
                continue
            row = {"type": device["type"], "name": None}
            name = device.get("name")
            if isinstance(name, str) and _NAME.fullmatch(name):
                row["name"] = name
            for key in ("vram_total", "vram_free"):
                value = device.get(key)
                row[key + "_bytes"] = value if type(value) is int and 0 <= value <= 2**54 else None
            if (row["vram_total_bytes"] is not None and row["vram_free_bytes"] is not None
                    and row["vram_free_bytes"] > row["vram_total_bytes"]):
                row["vram_free_bytes"] = None
            result["devices"].append(row)
    return result


def _gpu_metrics():
    unavailable = {"source": None, "devices": []}
    # Ignore the current working directory, empty PATH entries and relative
    # PATH components, which could execute a project-supplied binary.
    import os
    from pathlib import Path
    entries = [p for p in os.get_exec_path() if p and Path(p).is_absolute()]
    tool = next((Path(p) / _GPU_TOOL for p in entries
                 if (Path(p) / _GPU_TOOL).is_file() and os.access(Path(p) / _GPU_TOOL, os.X_OK)), None)
    if tool is None:
        return unavailable
    try:
        result = subprocess.run([str(tool), "--query-gpu=index,utilization.gpu,memory.used,memory.total",
                                 "--format=csv,noheader,nounits"],
                                stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=1.5,
                                check=True)
        if len(result.stdout) > 4096:
            return unavailable
        rows = []
        for row in csv.reader(result.stdout.splitlines()):
            if len(row) != 4:
                continue
            index, util, used, total = (_metric(v) for v in row)
            if index is None or index >= 128:
                continue
            if util is not None and util > 100:
                util = None
            if used is not None and total is not None and used > total:
                used = None
            if any(v is not None for v in (util, used, total)):
                rows.append({"index": index, "utilization_percent": util,
                             "memory_used_mib": used, "memory_total_mib": total})
        return {"source": "nvidia-smi", "devices": rows} if rows else unavailable
    except (OSError, ValueError, subprocess.SubprocessError):
        return unavailable


def _metric(value):
    value = value.strip()
    return int(value) if re.fullmatch(r"[0-9]{1,9}", value) else None


def _queue_observation(base):
    """Cache only sanitized counts and private proof digests, never queue graphs."""
    with _QUEUE_LOCK:
        if _QUEUE_CACHE["base"] == base and monotonic() - _QUEUE_CACHE["last"] < 1.0:
            return _QUEUE_CACHE["summary"], _QUEUE_CACHE["proofs"]
        summary, proofs = None, {}
        try:
            queue = _local_get(base, "/queue")
            running, pending = queue.get("queue_running"), queue.get("queue_pending")
            if isinstance(running, list) and isinstance(pending, list):
                summary = {"running": len(running), "pending": len(pending)}
                priorities = [entry[0] if isinstance(entry, list) and entry else None for entry in pending]
                positions = {}
                if (all(type(n) in (int, float) and -2**53 <= n <= 2**53 and math.isfinite(n)
                        for n in priorities) and len(set(priorities)) == len(priorities)):
                    positions = {n: i for i, n in enumerate(sorted(priorities), 1)}
                ambiguous = set()
                for status, entries in (("running", running), ("queued", pending)):
                    for row in entries:
                        if not (isinstance(row, list) and len(row) >= 3 and isinstance(row[1], str)
                                and re.fullmatch(r"[A-Za-z0-9_-]{1,128}", row[1]) and isinstance(row[2], dict)):
                            continue
                        if row[1] in proofs:
                            ambiguous.add(row[1])
                            continue
                        try:
                            checksum = storage.sha(storage.encoded(row[2]))
                        except (ValueError, TypeError, RecursionError):
                            continue
                        position = positions.get(row[0]) if status == "queued" and positions else None
                        proofs[row[1]] = (checksum, status, position)
                for job_id in ambiguous:
                    proofs.pop(job_id, None)
        except (OSError, ValueError, RuntimeError, http.client.HTTPException, RecursionError):
            pass
        _QUEUE_CACHE.update(last=monotonic(), base=base, summary=summary, proofs=proofs)
        return summary, proofs


def verified_queue_progress(bindings):
    """Map authenticated native dispatch receipts to same-ID, same-graph queue observations."""
    if not bindings:
        return {}
    try:
        _, proofs = _queue_observation(_selected_endpoint())
    except (OSError, ValueError, RuntimeError, http.client.HTTPException, RecursionError):
        return {}
    result = {}
    for local_id, receipt in bindings.items():
        proof = proofs.get(receipt["job_id"])
        if proof is not None and proof[0] == receipt["graph_sha256"]:
            result[local_id] = {"status": proof[1],
                                "source": "comfyui_queue_matching_dispatch",
                                "queue_position": proof[2],
                                "queue_scope": "comfyui_global",
                                "node": None, "step": None, "total_steps": None,
                                "node_status": "unavailable", "sampling_status": "unavailable",
                                "reason": _NO_PROGRESS["reason"]}
    return result

def monitor():
    """Return safe telemetry only; queue graph, IDs, server argv and URLs stay private."""
    report = {"status": "unavailable", "checked_at": _utcnow(),
              "queue": {"scope": "comfyui_global", "running": None, "pending": None},
              "system": {"comfyui_version": None, "devices": []},
              "gpu": _gpu_metrics(), "progress": dict(_NO_PROGRESS)}
    errors = (OSError, ValueError, RuntimeError, http.client.HTTPException, RecursionError)
    try:
        chosen = _selected_endpoint()
        system = _available_system(_local_get(chosen, "/system_stats"))
    except errors:
        return report
    if system is None:
        return report
    report.update(system=system, status="degraded")
    queue, _ = _queue_observation(chosen)
    if queue is not None:
        report["queue"].update(queue)
        report["status"] = "online"
    return report
