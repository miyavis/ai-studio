"""Access local ComfyUI and verify output ownership, media format and candidate paths."""
from __future__ import annotations

import json
from pathlib import Path
import re
import subprocess
from urllib.parse import urlsplit

from ai_studio.core.comfy import client as comfy_client
from .graph import _OUTPUT
from .inputs import _EXTENSIONS, _HASH, _MAX_OUTPUT, _contained, _need, _obj, _read, _relative, _text


def _output_entry(entry, kind):
    _obj(entry, "ComfyUI output entry")
    _need(entry.get("type") == "output", "unexpected ComfyUI output type")
    name = _text(entry.get("filename"), "output filename")
    path = _relative(name)
    _need(len(path.parts) == 1 and path.name == name, "unsafe output filename")
    sub = entry.get("subfolder", "")
    _need(isinstance(sub, str), "invalid output subfolder")
    if sub:
        _relative(sub)
    suffix = path.suffix.lower()
    _need(suffix in _EXTENSIONS[kind], f"unsupported {kind} output extension")
    return suffix


class LocalVisualClient:
    """Thin adapter around the configured *local* ComfyUI and its output directory."""
    def __init__(self):
        url = urlsplit(comfy_client.endpoint())
        _need(url.scheme in ("http", "https") and url.hostname in ("localhost","127.0.0.1","::1")
              and not (url.username or url.password or url.query or url.fragment),
              "production adapter requires loopback ComfyUI; no remote fallback")
        self.output_root = comfy_client.output_dir()
        _need(self.output_root.is_dir() and self.output_root != comfy_client.BASE_DIR.resolve(),
              "set config.json comfy_output to the actual local ComfyUI/output directory")
        self.prefix = None
    def capabilities(self):
        return comfy_client._get_json(comfy_client.endpoint() + "/object_info", timeout=10,
                                      operation="ComfyUI /object_info", retries=0)
    def upload_image(self, path):
        return comfy_client.upload_image(path)
    def submit(self, graph):
        prefix, = [n["inputs"].get("filename_prefix") for n in graph.values() if n["class_type"] in _OUTPUT]
        _need(isinstance(prefix, str) and re.fullmatch(r"production_[0-9a-f]{32}", prefix), "invalid output prefix")
        self.prefix = prefix
        return comfy_client.queue_prompt(graph, preflight=False)  # already checked before durable dispatch
    def wait(self, job):
        return comfy_client.wait_for_completion(job)
    def read_output(self, entry):
        _need(self.prefix and entry["filename"].startswith(self.prefix + "_"), "output does not belong to this job")
        relative = Path(entry.get("subfolder") or "") / entry["filename"]
        return _read(_contained(self.output_root, str(relative)), _MAX_OUTPUT)


def _silent_video(path, suffix):
    # A graph's self-description alone cannot attest to silent video output.
    # Restrict demuxers/protocols: do not follow references in playlists.
    from ai_studio.core.media.utils import ffprobe_bin
    binary = ffprobe_bin()
    _need(bool(binary), "需要 ffprobe 验证候选只有静音视频流")
    probe = subprocess.run([binary, "-v", "error", "-protocol_whitelist", "file",
                            "-format_whitelist", "mov,matroska,webm", "-show_entries",
                            "format=format_name:stream=codec_type", "-of", "json", str(path)],
                           capture_output=True, timeout=20, check=True)
    result = json.loads(probe.stdout)
    types = [stream.get("codec_type") for stream in result.get("streams", [])]
    _need(types == ["video"], "expected exactly one silent visual stream")
    _need(_EXTENSIONS["video"][suffix] in result.get("format", {}).get("format_name", "").split(","),
          "video format and extension differ")


def _candidate_base(root, sid, asset_namespace=None):
    # Writes may not follow an output symlink, even one pointing at another
    # directory *inside* a project (it could be the user's approved library).
    base = root
    parts = ("output", "production", "candidates", str(sid))
    if asset_namespace is not None:
        import stat
        _need(isinstance(asset_namespace,tuple) and len(asset_namespace)==2
              and all(isinstance(x,str) and _HASH.fullmatch(x) for x in asset_namespace),
              "invalid asset task candidate namespace")
        parts = ("output", "asset_tasks", *asset_namespace, "renders")
    for part in parts:
        base = base / part
        _need(not base.is_symlink() and (not base.exists() or base.is_dir()), "unsafe candidate output directory")
        if asset_namespace is not None and base.exists():
            info = base.lstat()
            _need(not getattr(info,"st_file_attributes",0)&getattr(stat,"FILE_ATTRIBUTE_REPARSE_POINT",0),
                  "unsafe asset task output directory junction")
    return base
