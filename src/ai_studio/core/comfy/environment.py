"""Resolve a *selected* local ComfyUI instance without assuming a distribution.

Discovery is read-only; never start processes or install packages;
explicit endpoints are never changed. A configured directory is explicit user authority, while
automatic inference requires a verified main.py layout and active evidence.
"""
from __future__ import annotations

import json
import os
import subprocess
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit


@dataclass(frozen=True)
class Layout:
    kind: str
    root: Path | None
    input_dir: Path | None
    output_dir: Path | None
    source: str
    version: str | None = None

    def as_dict(self):
        return {key: str(value) if isinstance(value, Path) else value for key, value in vars(self).items()}


def loopback(url):
    try:
        u = urlsplit(url)
        return (u.scheme in ("http", "https") and u.hostname in ("127.0.0.1", "::1", "localhost")
                and not (u.username or u.password or u.query or u.fragment)
                and u.path in ("", "/") and (u.port is None or 1 <= u.port <= 65535))
    except ValueError:
        return False


def _absolute(value, label, *, directory=True):
    if not isinstance(value, (str, Path)) or not str(value).strip():
        raise ValueError(f"{label} must be a nonempty absolute path")
    p = Path(value).expanduser()
    if not p.is_absolute():
        raise ValueError(f"{label} is relative; configure an explicit absolute path")
    p = p.resolve()
    if directory and not p.is_dir():
        raise ValueError(f"{label} does not exist: {p}")
    return p


def _is_root(path):
    return (path / "main.py").is_file() and (path / "folder_paths.py").is_file()


def _root(path, label):
    root = _absolute(path, label)
    if not _is_root(root):
        raise ValueError(f"{label} is not a ComfyUI root (main.py/folder_paths.py missing): {root}")
    return root


def roots_for_python(executable):
    """Recognize only adjacent, validated installations, not disk-wide scans."""
    path = Path(executable).expanduser()
    if not path.is_absolute() or not path.is_file():
        return []
    path = path.resolve()
    parents = list(path.parents)[:4]
    candidates = []
    for parent in parents:
        for root in (parent, parent / "ComfyUI"):
            if _is_root(root) and root.resolve() not in candidates:
                candidates.append(root.resolve())
    return candidates


def _flag(argv, flag):
    values = []
    for i, word in enumerate(argv):
        if word == flag:
            if i + 1 >= len(argv) or argv[i+1].startswith("--"):
                raise ValueError(f"ComfyUI {flag} has no value")
            values.append(argv[i+1])
        elif word.startswith(flag + "="):
            values.append(word[len(flag)+1:])
    if len(values) > 1:
        raise ValueError(f"ComfyUI {flag} is ambiguous; provide explicit paths")
    return values[0] if values else None


def _configured(config, environ, name):
    return environ.get(name.upper()) or config.get(name)


def _kind(root, candidates):
    if not root:
        return "explicit"
    if any(part.lower() == "comfyui-installs" for part in root.parts):
        return "desktop-layout"
    for exe in candidates:
        if root in roots_for_python(exe):
            name = Path(exe).parent.name.lower()
            if name == "python_embeded":
                return "portable"
            if name == "python" and root.parent.name.lower().startswith("comfyui-aki"):
                return "aki"
            if name == "python" and root.name.lower() == "comfyui":
                # Some AKI builds have customized installation folder names.
                return "aki-layout"
    if root.parent.name.lower().startswith("comfyui-aki"):
        return "aki"
    if (root.parent / "python_embeded" / "python.exe").is_file():
        return "portable"
    return "native"


def resolve_layout(config, environ, stats, process_executables=()):
    """Pure resolver apart from existence checks. stats comes only from selected loopback."""
    system = stats.get("system", {}) if isinstance(stats, dict) else {}
    if not isinstance(system, dict):
        raise ValueError("Invalid ComfyUI system_stats")
    argv = system.get("argv", [])
    if not isinstance(argv, list) or any(not isinstance(x, str) for x in argv):
        raise ValueError("Invalid ComfyUI argv")
    # Explicit values are always absolute, never interpreted relative to AI Studio.
    configured_root = _configured(config, environ, "comfy_root")
    explicit_root = _root(configured_root, "comfy_root") if configured_root else None
    candidates = list(process_executables)
    process_roots = {p for exe in candidates for p in roots_for_python(exe)}
    active_root = None
    if argv and Path(argv[0]).name.lower() == "main.py" and Path(argv[0]).is_absolute():
        active_root = _root(Path(argv[0]).parent, "active ComfyUI root")
        if process_roots and active_root not in process_roots:
            raise ValueError("ComfyUI active script and listening Python installation disagree")
    elif process_roots and argv:
        if len(process_roots) != 1:
            raise ValueError("Multiple active ComfyUI installations; configure comfy_root and exact URL")
        if Path(argv[0]).name.lower() == "main.py":
            active_root = next(iter(process_roots))
    if explicit_root and active_root and explicit_root != active_root:
        raise ValueError("comfy_root does not match the active ComfyUI installation")
    root = active_root or explicit_root
    # The older config pointed directly at the distribution's interpreter.
    # Only use that explicit hint if no active root is known; a selected running
    # service takes precedence over an unrelated helper Python.
    if root is None:
        configured_output = _configured(config, environ, "comfy_output")
        if configured_output:
            selected = _absolute(configured_output, "comfy_output")
            if selected.name.lower() == "output" and _is_root(selected.parent):
                root = selected.parent
        if root is None and config.get("aki_python"):
            old_roots = roots_for_python(config["aki_python"])
            if len(old_roots) == 1:
                root = old_roots[0]
    data_base = _flag(argv, "--base-directory")
    base_dir = _absolute(data_base, "--base-directory") if data_base and Path(data_base).is_absolute() else root

    def directory(name, flag, basename):
        configured = _configured(config, environ, name)
        direct = _absolute(configured, name) if configured else None
        override = _flag(argv, flag)
        if override:
            if not Path(override).is_absolute():
                if direct:
                    return direct  # only user-specified absolute path resolves unknown server CWD
                raise ValueError(f"{flag} is relative to the server working directory; configure {name}")
            value = _absolute(override, flag)
            if direct and direct != value:
                raise ValueError(f"{name} does not match active {flag}")
            return value
        if direct:
            if active_root and base_dir and (not data_base or Path(data_base).is_absolute()):
                implied = (base_dir / basename).resolve()
                if direct != implied:
                    raise ValueError(f"{name} does not match active default {basename} directory")
            return direct
        if data_base and not Path(data_base).is_absolute():
            raise ValueError(f"--base-directory is relative; configure {name}")
        if base_dir and (base_dir / basename).is_dir():
            return (base_dir / basename).resolve()
        return None

    output = directory("comfy_output", "--output-directory", "output")
    input_dir = directory("comfy_input", "--input-directory", "input")
    # Intentionally do not derive input from a custom output's parent.
    if output is None:
        raise ValueError("Cannot safely identify ComfyUI output; set config.json comfy_root/comfy_output")
    source = "active" if active_root or _flag(argv, "--output-directory") else "configured"
    return Layout(_kind(root, candidates), root, input_dir, output, source,
                  system.get("comfyui_version") if isinstance(system.get("comfyui_version"), str) else None)


def windows_listening_python(url):
    """Read only executable paths for processes listening on the configured TCP port."""
    if os.name != "nt" or not loopback(url):
        return []
    parsed = urlsplit(url)
    port = parsed.port or (443 if parsed.scheme == "https" else 80)
    # Numeric port from parsed URL, never splice arbitrary user text into PowerShell.
    command = (
        f"$listeners = @(Get-NetTCPConnection -State Listen -LocalPort {port} -ErrorAction Stop); "
        "$ids = @($listeners | Select-Object -ExpandProperty OwningProcess -Unique); "
        "$paths = @($ids | ForEach-Object { (Get-CimInstance Win32_Process "
        "-Filter ('ProcessId=' + $_) -ErrorAction Stop).ExecutablePath }); "
        "ConvertTo-Json -InputObject $paths -Compress"
    )
    try:
        result = subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", command],
                                capture_output=True, text=True, timeout=8, check=True)
        paths = json.loads(result.stdout)
        if isinstance(paths, list):
            return [Path(x) for x in paths if isinstance(x, str)
                    and Path(x).name.lower() in ("python.exe", "pythonw.exe")]
    except (OSError, ValueError, subprocess.SubprocessError):
        pass
    return []


_MODEL_SUFFIXES = (".safetensors", ".ckpt", ".gguf", ".pt", ".pth", ".bin")
_MODEL_FIELDS = {"unet_name", "ckpt_name", "clip_name", "vae_name", "lora_name", "adapter_name",
                 "latent_upscale_model", "model_name", "model_patch_name", "name"}
def inspect_graph(graph, capabilities):
    """Read-only availability, not permission to generate or proof of visual quality."""
    if not isinstance(graph, dict) or not isinstance(capabilities, dict) or not capabilities:
        raise ValueError("Invalid workflow or ComfyUI /object_info")
    missing_nodes, missing_models, unknown_models = set(), [], []
    modules = {}
    for node in graph.values():
        if not isinstance(node, dict) or not isinstance(node.get("class_type"), str):
            continue
        cls = node["class_type"]
        info = capabilities.get(cls)
        if not isinstance(info, dict):
            missing_nodes.add(cls)
            continue
        module = info.get("python_module")
        modules[cls] = module if isinstance(module, str) else "unknown"
        groups = info.get("input", {})
        fields = {}
        if isinstance(groups, dict):
            for group in ("required", "optional"):
                if isinstance(groups.get(group), dict):
                    fields.update(groups[group])
        inputs = node.get("inputs", {})
        if not isinstance(inputs, dict):
            continue
        for key, value in inputs.items():
            if key not in _MODEL_FIELDS and not (cls == "Qwen3Loader" and key == "repo_id"):
                continue
            if not isinstance(value, str) or not value:
                continue
            if not value.lower().endswith(_MODEL_SUFFIXES) and not (cls == "Qwen3Loader" and key == "repo_id"):
                continue
            schema = fields.get(key)
            choices = None
            if isinstance(schema, (list, tuple)) and schema:
                if isinstance(schema[0], (list, tuple)):
                    choices = schema[0]
                elif schema[0] == "COMBO" and len(schema) > 1 and isinstance(schema[1], dict):
                    choices = schema[1].get("options")
            row = {"node": cls, "field": key, "value": value}
            if cls == "Qwen3Loader" and key == "repo_id":
                unknown_models.append(row)  # selectable repository is not proof of installed files
            elif not isinstance(choices, (list,tuple)) or not all(isinstance(x, str) for x in choices):
                unknown_models.append(row)
            elif value not in choices:
                missing_models.append(row)
    if missing_nodes or missing_models:
        status = "blocked"
    elif unknown_models:
        status = "needs_check"
    else:
        status = "ready"
    return {"status":status, "missing_nodes":sorted(missing_nodes), "missing_models":missing_models,
            "unverified_models":unknown_models, "node_modules":modules}

def windows_comfy_ports():
    """Find listening ports owned by plausible local ComfyUI Python processes.
    Only called before the first operation when no explicit URL was configured.
    The caller probes at most a bounded number of candidate ports via system_stats.
    """
    if os.name != "nt":
        return []
    command = (
        "$p = @(Get-CimInstance Win32_Process -Filter \"Name='python.exe' OR Name='pythonw.exe'\" -ErrorAction Stop | "
        "Where-Object { $_.CommandLine -match '(?i)main\\.py(?:[\"\\s]|$)' }); "
        "$ids = @($p | Select-Object -ExpandProperty ProcessId); "
        "$ports = @(Get-NetTCPConnection -State Listen -ErrorAction Stop | "
        "Where-Object { ($ids -contains $_.OwningProcess) -and $_.LocalAddress -in @('127.0.0.1','0.0.0.0','::','::1') } | "
        "Select-Object -ExpandProperty LocalPort -Unique); "
        "ConvertTo-Json -InputObject $ports -Compress"
    )
    try:
        result=subprocess.run(["powershell.exe","-NoProfile","-NonInteractive","-Command",command],
                              capture_output=True,text=True,timeout=8,check=True)
        values=json.loads(result.stdout)
        if isinstance(values,list):
            return sorted({x for x in values if type(x) is int and 1 <= x <= 65535})
    except (OSError, ValueError, subprocess.SubprocessError):
        pass
    return []


def choose_local_endpoint(ports, probe, *, default=8188):
    """Probe only the known default and bounded OS-derived listeners.
    No broad port scan; fail closed rather than silently selecting one of two servers.
    """
    candidates=sorted(set(ports)|{default})
    if len(candidates)>16:
        raise ValueError("ComfyUI 候选端口过多，请显式配置 comfy_url")
    found=[]
    for port in candidates:
        if type(port) is not int or not 1<=port<=65535:
            continue
        # Prefer the original endpoint and count aliases only once per port.
        for origin in ("http://127.0.0.1", "http://[::1]", "https://127.0.0.1", "https://[::1]"):
            url=f"{origin}:{port}"
            try:
                stats=probe(url)
            except (OSError,RuntimeError,ValueError):
                continue
            system=stats.get("system",{}) if isinstance(stats,dict) else {}
            if isinstance(system,dict) and isinstance(system.get("comfyui_version"),str) and system["comfyui_version"].strip():
                found.append(url)
                break
    if len(found)>1:
        raise ValueError("检测到多个运行中的 ComfyUI，请在 config.json 指定 comfy_url："+"、".join(found))
    return found[0] if found else f"http://127.0.0.1:{default}"

# Never expose raw server argv: it may include private paths or credentials.
_BOOLEAN_FLAGS = {"--gpu-only","--highvram","--lowvram","--novram","--cpu",
                  "--disable-dynamic-vram","--enable-dynamic-vram","--disable-async-offload",
                  "--disable-smart-memory","--force-fp16","--force-fp32","--fast-disk",
                  "--disable-fast-disk","--use-pytorch-cross-attention","--use-sage-attention",
                  "--disable-cuda-graphs","--use-flash-attention","--use-ck-attention",
                  "--use-split-cross-attention","--use-quad-cross-attention","--disable-xformers",
                  "--force-upcast-attention","--dont-upcast-attention","--fast",
                  "--cache-none","--cache-ram","--cache-classic","--high-ram"}
_NUMERIC_FLAGS = {"--reserve-vram","--vram-headroom"}

def hardware_profile(stats):
    if not isinstance(stats,dict):
        return {}
    system=stats.get("system",{})
    if not isinstance(system,dict):
        return {}
    out={key:system.get(key) for key in ("os","comfyui_version","python_version","pytorch_version")
         if isinstance(system.get(key),str)}
    if type(system.get("ram_total")) is int and system["ram_total"]>=0:
        out["ram_gib"]=round(system["ram_total"]/2**30,2)
    out["devices"]=[]
    for device in stats.get("devices",[]) if isinstance(stats.get("devices"),list) else []:
        if not isinstance(device,dict):
            continue
        row={key:device[key] for key in ("name","type") if isinstance(device.get(key),str)}
        for key,target in (("vram_total","vram_gib"),("vram_free","vram_free_gib")):
            if type(device.get(key)) is int and device[key]>=0:row[target]=round(device[key]/2**30,2)
        out["devices"].append(row)
    argv=system.get("argv",[])
    safe=[]
    if isinstance(argv,list) and all(isinstance(x,str) for x in argv):
        for word in argv[1:]:
            if word in _BOOLEAN_FLAGS:
                safe.append(word)
        for name in sorted(_NUMERIC_FLAGS):
            try:
                value=_flag(argv,name)
                if value is not None:
                    import math
                    number=float(value)
                    if math.isfinite(number) and number>=0:safe.append(name+"="+str(number))
            except (ValueError,OverflowError):
                pass
    out["known_startup_flags"]=safe
    out["recommendations"]=["保留当前默认显存管理作为基线；逐一修改参数并比较相同工作流的显存、耗时和画质。"]
    if any(d.get("type")=="cuda" and 0<d.get("vram_gib",0)<=16 for d in out["devices"]):
        out["recommendations"].append("小显存 CUDA GPU：先采用官方支持的动态显存/异步卸载默认配置，降低批量与分段长度；不要默认启用 gpu-only/highvram。")
    if "--lowvram" in safe and "--disable-dynamic-vram" not in safe:
        out["recommendations"].append("已设置 lowvram；在动态显存启用的版本中可能无效，先核对运行日志。")
    if "--gpu-only" in safe or "--highvram" in safe:
        out["recommendations"].append("当前有强制驻留显存的参数，实机出现 OOM 时优先在测试 Build 取消并逐项比较。")
    attention = {"--use-pytorch-cross-attention","--use-sage-attention","--use-flash-attention",
                 "--use-ck-attention","--use-split-cross-attention","--use-quad-cross-attention"}
    if len(set(safe)&attention)>1:
        out["recommendations"].append("发现多个互斥全局注意力参数；每次只使用一种，固定工作流 A/B 比较。")
    if "--fast" in safe:
        out["recommendations"].append("已启用实验性 fast 优化；避免未经同种子画质、稳定性对照即用于正式交付。")
    return out
