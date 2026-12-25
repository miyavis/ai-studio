"""Strict native ACE-Step 1.5 DiT PEFT compatibility; never loads model tensors.

Official mapping: https://github.com/Comfy-Org/ComfyUI/blob/master/comfy/lora.py
Native loader: https://github.com/Comfy-Org/ComfyUI/blob/master/nodes.py
Local folder inventory: https://github.com/Comfy-Org/ComfyUI/blob/master/app/model_manager.py
"""
from __future__ import annotations

import ast
import hashlib
import json
import math
import os
from pathlib import Path
import re

from core.asset_tasks.ledger import storage
from .config import MusicError, need

_MAX_HEADER = 16 << 20
_MAX_ADAPTER = 1 << 30
_FLOATS = {"F32": 4, "F16": 2, "BF16": 2, "F64": 8}


def pin(cfg, route_id):
    """Normalize explicit recipe. No inactive/invalid adapter is ignored."""
    if cfg is None:
        return None
    need(isinstance(cfg, dict) and set(cfg) == {"name", "sha256", "strength", "base_route",
                                                "authorize_original_style", "accept_adapter_license"},
         "music.lora 必须是完整的显式授权配方或 null")
    name, sha, strength = cfg["name"], cfg["sha256"], cfg["strength"]
    need(isinstance(name, str) and name.endswith(".safetensors") and len(name) <= 1000,
         "LoRA 仅支持 ComfyUI 已安装的 .safetensors 相对名称")
    try:
        storage.relative(name)
    except ValueError as exc:
        raise MusicError("LoRA 相对名称不安全") from exc
    need(isinstance(sha, str) and re.fullmatch(r"[a-f0-9]{64}", sha), "LoRA 需要精确的 SHA-256")
    need(type(strength) in (int, float) and math.isfinite(strength) and 0 < strength <= 1,
         "LoRA 强度必须大于 0 且不超过 1；禁用需移除 music.lora")
    need(cfg["base_route"] == route_id and route_id in
         ("ace-step-turbo", "ace-step-xl-turbo", "ace-step-xl-sft"),
         "LoRA 必须匹配选定的 ACE-Step 2B/XL Turbo/SFT 基座，不会自动丢弃")
    need(cfg["authorize_original_style"] is True and cfg["accept_adapter_license"] is True,
         "仅允许已确认原创风格、来源和许可的 LoRA")
    return {**cfg, "strength": float(strength)}


def resolve_file(folders, category, name):
    """Resolve exact selector across real ComfyUI search roots; reject ambiguity."""
    need(isinstance(folders, list) and len(folders) <= 128, "服务器模型目录清单不可验证")
    rows = [row for row in folders if isinstance(row, dict) and row.get("name") == category]
    need(len(rows) == 1, f"服务器未提供 {category} 精确模型目录")
    roots = rows[0].get("folders")
    need(isinstance(roots, list) and 0 < len(roots) <= 64, "服务器模型目录清单不可验证")
    rel = storage.relative(name)
    found = []
    for raw in roots:
        need(isinstance(raw, str) and Path(raw).is_absolute(), "模型目录必须是服务器本机绝对路径")
        root = Path(raw)
        if not root.exists():
            # A dangling symlink is not a missing configured folder.
            need(not root.is_symlink(), "服务器模型目录链接不可验证")
            continue
        root = storage.root_path(root)
        path = storage.checked(root, rel)
        if path.exists():
            need(path.lstat().st_nlink == 1, "模型权重不得为硬链接")
            found.append((root, rel))
    need(len(found) == 1, f"{category} 中权重 {name!r} 缺失或在多个模型目录重复，无法证明选中内容")
    return found[0]


def _unique(pairs):
    obj = {}
    for key, value in pairs:
        need(key not in obj, "safetensors 头部包含重复字段")
        obj[key] = value
    return obj


def _snapshot(root, rel, *, full_hash=False):
    p = storage.checked(root, rel)
    before = storage.version(root, rel)
    need(before[2] > 8 and (not full_hash or before[2] <= _MAX_ADAPTER), "LoRA 文件大小超限或无效")
    h = hashlib.sha256()
    with p.open("rb") as f:
        st = os.fstat(f.fileno())
        need((st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns) == before and st.st_nlink == 1,
             "模型文件在打开时变化")
        prefix = f.read(8)
        size = int.from_bytes(prefix, "little")
        need(len(prefix) == 8 and 0 < size <= _MAX_HEADER and size + 8 < before[2],
             "safetensors 头部大小无效")
        raw = f.read(size)
        need(len(raw) == size, "safetensors 头部不完整")
        header = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique)
        need(isinstance(header, dict) and 0 < len(header) <= 65536, "safetensors 头部不可验证")
        if full_hash:
            h.update(prefix)
            h.update(raw)
            length = len(raw) + 8
            for chunk in iter(lambda: f.read(1 << 20), b""):
                length += len(chunk)
                need(length <= before[2], "LoRA 在读取时变化")
                h.update(chunk)
            need(length == before[2], "LoRA 文件读取不完整")
    need(storage.version(root, rel) == before, "模型文件在读取时变化")
    return header, before[2] - size - 8, h.hexdigest() if full_hash else hashlib.sha256(raw).hexdigest()


def _tensor(value, payload_size):
    need(isinstance(value, dict) and value.get("dtype") in _FLOATS and
         isinstance(value.get("shape"), list) and all(type(n) is int and 0 < n <= 1 << 22 for n in value["shape"]) and
         len(value["shape"]) <= 2, "LoRA 仅支持标准浮点 PEFT 矩阵")
    off = value.get("data_offsets")
    need(isinstance(off, list) and len(off) == 2 and all(type(x) is int for x in off) and
         0 <= off[0] < off[1] <= payload_size and
         off[1] - off[0] == _FLOATS[value["dtype"]] * math.prod(value["shape"]),
         "LoRA 张量尺寸与真实字节范围不一致")
    return tuple(value["shape"]), tuple(off)


def validate_peft(adapter, adapter_size, base, base_size):
    """Every official PEFT decoder target must exist with matching base shape."""
    pairs, spans = {}, []
    for name, tensor in adapter.items():
        if name == "__metadata__":
            continue
        match = re.fullmatch(r"base_model\.model\.([A-Za-z0-9_.]+)\.(lora_A\.weight|lora_B\.weight|alpha)", name)
        need(match is not None, "仅支持官方 ACE-Step decoder PEFT A/B 权重；拒绝 LoKR、CLIP 或未知键")
        shape, offset = _tensor(tensor, adapter_size)
        spans.append(offset)
        pairs.setdefault(match[1], {})[match[2]] = shape
    need(pairs and len(pairs) <= 4096, "LoRA 不含可验证的 decoder 权重或超出上限")
    spans.sort()
    need(spans and spans[0][0] == 0 and spans[-1][1] == adapter_size and
         all(a[1] == b[0] for a, b in zip(spans, spans[1:])), "LoRA 张量数据必须完整且不重叠")
    ranks = set()
    for target, values in pairs.items():
        a, b = values.get("lora_A.weight"), values.get("lora_B.weight")
        need(a is not None and b is not None and len(a) == len(b) == 2 and a[0] == b[1] and a[0] <= 512,
             "LoRA A/B 矩阵配对或秩不兼容")
        need("alpha" not in values or values["alpha"] in ((), (1,)), "LoRA alpha 无效")
        suffix = f"decoder.{target}.weight"
        matches = [v for k, v in base.items() if (k == suffix or k.endswith("." + suffix))]
        need(len(matches) == 1 and isinstance(matches[0], dict) and matches[0].get("shape") == [b[0], a[1]],
             "LoRA decoder 张量与所选实际基座维度不匹配（2B/XL、权重格式或目标层不同）")
        _tensor(matches[0], base_size)
        ranks.add(a[0])
    return {"format": "ace-step-1.5-native-peft-dit", "matched_targets": len(pairs), "ranks": sorted(ranks)}


def _native_mapping(source):
    if not isinstance(source, bytes) or len(source) > 2 << 20:
        return False
    try:
        tree = ast.parse(source)
    except (ValueError, SyntaxError):
        return False
    for node in ast.walk(tree):
        if not isinstance(node, ast.If) or ast.unparse(node.test) != "isinstance(model, comfy.model_base.ACEStep15)":
            continue
        subsystem = ast.Module(body=node.body, type_ignores=[])
        constants = {n.value for n in ast.walk(subsystem) if isinstance(n, ast.Constant) and isinstance(n.value, str)}
        if {"diffusion_model.decoder.", "base_model.model.{}"} <= constants and any(
                isinstance(n, ast.Name) and n.id == "key_map" for n in ast.walk(subsystem)):
            return True
    return False


def verify(folders, route, adapter, native_source):
    """Return non-path evidence for exact local adapter and actual base shapes."""
    # Runtime installation source must contain native decoder-key mapping; a
    # generic LoraLoaderModelOnly existed before ACE-Step 1.5 support.
    need(_native_mapping(native_source),
         "实际 ComfyUI 安装未证明 ACE-Step 1.5 原生 PEFT decoder 映射；请更新官方版本")
    roots = resolve_file(folders, "loras", adapter["name"])
    head, payload, sha = _snapshot(*roots, full_hash=True)
    need(sha == adapter["sha256"], "LoRA 实际文件 SHA-256 与配方不一致")
    folder, base_name = route.weights[0].split("/", 1)
    base, base_size, base_sha = _snapshot(*resolve_file(folders, folder, base_name))
    proof = validate_peft(head, payload, base, base_size)
    return {**proof, "adapter_sha256": sha, "base_header_sha256": base_sha,
            "native_mapping_sha256": hashlib.sha256(native_source).hexdigest()}
