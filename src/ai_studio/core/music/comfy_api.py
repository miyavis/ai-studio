"""Local native audio submission, recovery, and result provenance."""
from __future__ import annotations

from contextlib import contextmanager
import re
import time

from ai_studio.core.asset_tasks.ledger import storage as asset_storage
from ai_studio.core.comfy import client as comfy
from ai_studio.core.comfy.history_identity import graph_matches
from ai_studio.core.media.utils import ffmpeg_bin, ffprobe_bin

from . import storage as ledger
from .config import need
from .graphs import LEGACY_OUTPUT_CLASS, OUTPUT, OUTPUT_CLASS, OUTPUT_KEY

_REJECTED = {"invalid_prompt_id", "no_prompt", "missing_node_type", "prompt_no_outputs",
             "prompt_outputs_failed_validation"}


def confirmed_rejection(exc):
    evidence = getattr(exc, "prompt_rejection", None)
    if not isinstance(exc, comfy.ComfyRequestError) or exc.status != 400 or evidence is None:
        return None
    validate_rejection(evidence)
    return evidence


def validate_rejection(record):
    need(isinstance(record, dict) and set(record) == {"http_status", "error_type", "response_sha256"}
         and record["http_status"] == 400 and isinstance(record["error_type"], str)
         and record["error_type"] in _REJECTED, "音乐拒绝凭据无效")
    ledger.digest(record["response_sha256"])


def pending_hash(dispatch, accepted):
    return ledger.sha_object({"dispatch": dispatch, "submitted": accepted})


_JOB = re.compile(r"[A-Za-z0-9_-]{1,128}\Z")


def job_id(value):
    need(isinstance(value, str) and _JOB.fullmatch(value), "ComfyUI 缺少有效的 prompt_id")
    return value


def output_prefix(candidate):
    return "studio_music_" + ledger.candidate_id(candidate)


class LocalMusicClient:
    """The same direct, bounded loopback transport used by the workbench."""
    def __init__(self):
        from ai_studio.core.comfy.transport import LoopbackTransport
        self.transport = LoopbackTransport(comfy.endpoint())
        self.identity = self.transport.base

    @contextmanager
    def _scope(self):
        with comfy.scoped_transport(self.identity, self.transport):
            yield

    def capabilities(self):
        with self._scope():
            return comfy.object_info()

    def check_output(self):
        need(ffprobe_bin() and ffmpeg_bin(), "运行音乐生成前请安装 FFmpeg/ffprobe 并加入 PATH")
        with self._scope():
            self.output_root = asset_storage.root_path(comfy.output_dir())

    def verify_lora(self, route, pin):
        from .lora import verify
        with self._scope():
            folders = comfy._get_json(self.identity + "/experiment/models", timeout=10,
                                      operation="核验实际 ComfyUI 模型目录", retries=0)
            root = comfy.runtime_layout().root
        need(root is not None, "无法确认实际 ComfyUI 安装路径，LoRA 不会回退或忽略")
        root = asset_storage.root_path(root)
        native_source = asset_storage.bounded(root, "comfy/lora.py", 2 << 20)
        return verify(folders, route, pin, native_source)

    def submit(self, graph):
        with self._scope():
            # Durable dispatch is already on disk. A lost response is not a
            # definite failure and must not cause another POST.
            return comfy.queue_prompt(graph, preflight=False)

    def lookup(self, prompt):
        prompt = job_id(prompt)
        with self._scope():
            value = comfy._get_json(f"{self.identity}/history/{prompt}", timeout=10,
                                    operation="查询原音乐作业", retries=0)
        need(isinstance(value, dict) and set(value) <= {prompt}, "ComfyUI 返回了意外的历史记录")
        return value.get(prompt)

    def recent(self):
        with self._scope():
            value = comfy._get_json(f"{self.identity}/history?max_items=64", timeout=10,
                                    operation="查找未确认的原音乐作业", retries=0)
        need(isinstance(value, dict) and len(value) <= 64, "ComfyUI 返回了超限的历史记录")
        return value

    def wait(self, prompt):
        # Unlike wait_for_completion, preserve terminal error history so the
        # caller can verify prompt and graph identity before marking failed.
        deadline, delay = time.monotonic() + 1200, 2.0
        while time.monotonic() < deadline:
            hist = self.lookup(prompt)
            if hist is not None:
                return hist
            time.sleep(min(delay, max(0.0, deadline - time.monotonic())))
            delay = min(delay * 1.5, 8.0)
        return None

    def read_output(self, filename):
        return ledger.input_audio(self.output_root, filename)[0]


def dispatch_binding(start, graph, identity):
    return {"candidate_id": start["candidate_id"], "start_sha256": ledger.sha_object(start),
            "graph_sha256": ledger.sha_object(graph), "output_prefix": output_prefix(start["candidate_id"]),
            "backend": identity}


def checkpoints(root, cid, start, *, submitted=None):
    prefix = ledger.base(cid)
    accepted = submitted if submitted is not None else ledger.read(root, prefix + "/submitted.json")
    dispatched = ledger.read(root, prefix + "/dispatch.json")
    if dispatched is not None:
        need(set(dispatched) == {"candidate_id", "start_sha256", "graph_sha256", "output_prefix", "backend"}
             and dispatched["candidate_id"] == cid and dispatched["start_sha256"] == ledger.sha_object(start)
             and dispatched["output_prefix"] == output_prefix(cid) and isinstance(dispatched["backend"], str),
             "音乐提交凭据与原始候选不匹配")
        ledger.digest(dispatched["graph_sha256"])
    if accepted is not None:
        need(dispatched is not None and accepted == dispatched | {"prompt_id": job_id(accepted.get("prompt_id"))},
             "音乐作业 ID 与提交凭据不匹配")
    return dispatched, accepted


def history_status(history, receipt):
    prompt = history.get("prompt") if isinstance(history, dict) else None
    identity_error = "历史记录无法证明原音乐作业的图与 ID"
    need(isinstance(prompt, list) and len(prompt) >= 3 and prompt[1] == receipt["prompt_id"]
         and isinstance(prompt[2], dict), identity_error)
    graph = prompt[2]
    # Recent history can contain unrelated jobs. Reject them before hashing the
    # entire graph (including the bounded FLOAT-coercion fallback).
    sink = graph.get(OUTPUT)
    sink_class = sink.get("class_type") if isinstance(sink, dict) else None
    inputs = sink.get("inputs") if isinstance(sink, dict) else None
    need(sink_class in (OUTPUT_CLASS, LEGACY_OUTPUT_CLASS) and isinstance(inputs, dict)
         and inputs.get("filename_prefix") == receipt["output_prefix"]
         and (sink_class == LEGACY_OUTPUT_CLASS or inputs.get("format") == "flac"),
         "历史记录缺少已绑定音乐输出")
    status = history.get("status")
    need(isinstance(status, dict), "音乐历史记录缺少完成状态")
    need(graph_matches(graph, receipt["graph_sha256"]), identity_error)
    return status


def output_name(history, receipt):
    outputs = history.get("outputs")
    out = outputs.get(OUTPUT) if isinstance(outputs, dict) else None
    entries = out.get(OUTPUT_KEY) if isinstance(out, dict) else None
    need(isinstance(entries, list) and len(entries) == 1 and isinstance(entries[0], dict), "原音乐作业没有唯一声明的输出")
    entry = entries[0]
    name = entry.get("filename")
    need(entry.get("type") == "output" and entry.get("subfolder") == "" and isinstance(name, str)
         and re.fullmatch(re.escape(receipt["output_prefix"]) + r"_[0-9]+_?\.flac", name),
         "拒绝与原音乐作业不匹配的输出文件")
    return name
