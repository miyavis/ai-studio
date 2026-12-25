"""Opt-in, hash-pinned routing for local *visual-only* ComfyUI API graphs.

Planning never contacts a server. Dispatch checks the same route against fresh
/object_info, uploads only approved stills and writes a new review candidate.
This adapter deliberately has no generic node escape hatch or paid API fallback.
"""
from __future__ import annotations

import hashlib
import io
import json
import math
import re
import subprocess
import tempfile
import time
import uuid
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path, PureWindowsPath
from urllib.parse import urlsplit

from PIL import Image

from core.comfy import client as comfy_client
from core.director.camera import normalize_camera, still_direction
from core.director.continuity import still_continuity
from . import qwen_visual
from .image_contract import display_size, expected_canvas, require_canvas
from .prompt_contract import apply_still_prompts
from .krea_visual import is_krea_graph, validate_krea_graph
from .control_compat import (CONTROL_NODES, is_z_image_graph, validate_control_graph,
                             validate_control_canvas, validate_control_capabilities)


# Network/partner models, executable/custom script nodes, filesystem-only input
# readers and mixed audio-video generators are intentionally not enabled here.
_VISUAL = set("""
LoadImage LoadImageMask SaveImage ImageScale ImageScaleBy ImageCrop ImagePadForOutpaint
ImageCompositeMasked ImageBlend ImageBatch ImageFromBatch ImageInvert ImageToMask
MaskToImage InvertMask FeatherMask GrowMask CropMask MaskComposite SetLatentNoiseMask
EmptyLatentImage EmptySD3LatentImage LatentCompositeMasked RepeatLatentBatch
UNETLoader CLIPLoader DualCLIPLoader VAELoader CheckpointLoaderSimple
LoraLoader LoraLoaderModelOnly CLIPTextEncode CLIPVisionLoader CLIPVisionEncode
TextEncodeQwenImage21 ConditioningCombine ConditioningConcat ConditioningSetMask
ConditioningZeroOut ControlNetLoader ControlNetApply ControlNetApplyAdvanced
KSampler KSamplerAdvanced ModelSamplingSD3 ModelSamplingAuraFlow ModelSamplingDiscrete
VAEDecode VAEDecodeTiled VAEEncode VAEEncodeTiled VAEEncodeForInpaint
InpaintModelConditioning Canny WanImageToVideo WanFirstLastFrameToVideo
CreateVideo SaveVideo
""".split())
_VISUAL.update(CONTROL_NODES)
_LOAD = {"LoadImage", "LoadImageMask"}
_OUTPUT = {"SaveImage": ("image", {"images"}), "SaveVideo": ("video", {"videos","images","gifs"})}
_CONTROL_SCALARS = {"control_strength": "strength", "control_start_percent": "start_percent",
                    "control_end_percent": "end_percent"}
_SCALARS = {"prompt", "negative_prompt", "seed", "width", "height", "frames", "fps", "duration"} | set(_CONTROL_SCALARS)
_CATEGORIES = {"dialogue", "action", "establishing", "climax", "mv", "standard"}
_ASSET = re.compile(r"(?:source|mask|pose|depth|canny|ref_[1-9][0-9]*)\Z")
_HASH = re.compile(r"[a-fA-F0-9]{64}\Z")
_EXTENSIONS = {"image": {".png": "PNG", ".jpg": "JPEG", ".jpeg": "JPEG", ".webp": "WEBP"},
               "video": {".mp4": "mp4", ".webm": "webm"}}
_MAX_IMAGE = 64 << 20
_MAX_OUTPUT = 256 << 20
_ERRORS = (ValueError, TypeError, KeyError, OSError, RuntimeError, OverflowError,
           subprocess.SubprocessError, Image.DecompressionBombError)


def _need(condition, message):
    if not condition:
        raise ValueError(message)


def _obj(value, label):
    _need(isinstance(value, dict), f"{label} must be an object")
    return value


def _text(value, label):
    _need(isinstance(value, str) and value.strip(), f"missing {label}")
    return value.strip()


def _number(value, label, *, zero=False):
    _need(not isinstance(value, bool) and isinstance(value, (int, float))
          and math.isfinite(value) and (value >= 0 if zero else value > 0), f"invalid {label}")
    return value


def _relative(raw):
    label = _text(raw, "relative path")
    path = PureWindowsPath(label)
    _need(path.parts and not path.anchor and ".." not in path.parts
          and not any(":" in part or "\x00" in part for part in path.parts), "unsafe relative path")
    return Path(*path.parts)


def _contained(root, raw):
    path = (root / _relative(raw)).resolve()
    _need(path.is_relative_to(root), "path escapes its root")
    return path


def _read(path, maximum):
    _need(path.is_file(), f"missing file: {path.name}")
    with path.open("rb") as handle:
        data = handle.read(maximum + 1)
    _need(0 < len(data) <= maximum, f"invalid file size: {path.name}")
    return data


def _digest(data):
    return hashlib.sha256(data).hexdigest()


def _canonical(obj):
    return _digest(json.dumps(obj, ensure_ascii=False, allow_nan=False, sort_keys=True,
                              separators=(",", ":")).encode())


def _classify(project, shot, prod, settings):
    explicit = settings.get("shot_type", shot.get("shot_type"))
    if explicit is not None:
        _need(isinstance(explicit, str) and explicit in _CATEGORIES, "unrecognized shot_type")
        return explicit, "explicit shot_type"
    if shot.get("is_climax") is True:
        return "climax", "shot.is_climax=true"
    if shot.get("no_anchor") is True or shot.get("cast") == [] and shot.get("scene_id"):
        return "establishing", "no_anchor or scene-only cast"
    options = _obj(settings.get("assets", {}), "shot.production.assets")
    if shot.get("action") or _obj(options.get("controls", {}), "controls").get("pose"):
        return "action", "action metadata or requested pose control"
    kind = prod.get("kind", project.get("production_kind"))
    if kind == "mv":
        return "mv", "production kind is mv"
    if shot.get("lip_sync") is True or shot.get("narration") and shot.get("speaker"):
        return "dialogue", "lip_sync or speaker and narration"
    return "standard", "no explicit special shot metadata"


def _timing(project, shot, prod, settings):
    fps = _number(prod.get("fps", project.get("fps", 24)), "fps")
    _need(fps <= 240, "fps exceeds 240")
    shots = project.get("shots", [shot])
    _need(isinstance(shots, list), "project.shots must be a list")
    sid = shot["shot_id"]
    ids = [_obj(s, "shot").get("shot_id") for s in shots]
    _need(all(type(i) is int and i > 0 for i in ids) and len(set(ids)) == len(ids) and sid in ids,
          "shots must have unique positive integer IDs")
    shots = sorted(shots, key=lambda item: item["shot_id"])  # same canonical order as core.review.storyboard
    ids = [item["shot_id"] for item in shots]
    durations = [Decimal(str(_number(s.get("duration"), "shot.duration"))) for s in shots[:ids.index(sid)]]
    start = sum(durations, Decimal(0))
    duration = _number(shot.get("duration"), "shot.duration")
    def frame(t):
        return int((t * Decimal(str(fps))).to_integral_value(rounding=ROUND_HALF_UP))
    begin, end = frame(start), frame(start + Decimal(str(duration)))
    _need(end > begin, "shot shorter than one frame at project fps")
    result = {"duration": duration, "fps": fps, "start_frame": begin, "end_frame": end, "frames": end - begin}
    # Only annotate supplied editorial points. Never infer beats or open a soundtrack.
    markers = _obj(prod.get("timeline", {}), "production.timeline").get("markers", [])
    _need(isinstance(markers, list) and len(markers) <= 10000, "invalid timeline marker list")
    result["markers"] = []
    for raw in markers:
        marker = _obj(raw, "timeline marker")
        at = frame(Decimal(str(_number(marker.get("time"), "marker.time", zero=True))))
        label = _text(marker.get("label"), "marker.label")
        if begin <= at < end:
            result["markers"].append({"label": label, "frame": at, "offset_frame": at - begin})
    result["markers"].sort(key=lambda marker: marker["frame"])
    return result


def _estimate(wf):
    cfg = _obj(wf.get("estimate", {}), "estimate")
    out = {"gpu_seconds": None, "cost": None, "currency": None, "basis": "unknown"}
    for field in ("gpu_seconds", "cost"):
        if cfg.get(field) is not None:
            out[field] = _number(cfg[field], f"estimate.{field}", zero=True)
    if out["cost"] is not None:
        currency = _text(cfg.get("currency"), "estimate.currency")
        _need(bool(re.fullmatch("[A-Z]{3}", currency)), "currency must be an uppercase ISO code")
        out["currency"] = currency
    if any(out[k] is not None for k in ("cost", "gpu_seconds")):
        out["basis"] = "explicit workflow estimate; not measured"
    return out


def _binding_assets(plan, sid):
    _obj(plan, "asset plan")
    _need(plan.get("schema_version") == 1 and plan.get("shot_id") == sid, "asset plan belongs to another shot or schema")
    _need(plan.get("status") == "ready", "assets require review: " + str(plan.get("blocked_reasons") or plan.get("warnings")))
    records = [*plan.get("refs", []), *_obj(plan.get("controls", {}), "controls").values()]
    records += [plan[k] for k in ("source","mask") if plan.get(k) is not None]
    found = {}
    for record in records:
        _obj(record, "asset record")
        key = record.get("binding")
        _need(isinstance(key, str) and _ASSET.fullmatch(key) and key not in found, "invalid or duplicate asset binding")
        _need(_HASH.fullmatch(_text(record.get("sha256"), key + ".sha256")), f"invalid digest for {key}")
        found[key] = record
    _need(set(plan.get("binding_requirements", [])) == set(found), "missing required asset binding")
    return found


def _asset_path(root, record):
    path = _contained(root, record.get("path"))
    _need(path.suffix.lower() in _EXTENSIONS["image"], "only still image assets supported")
    return path


def _check_image(data, suffix, record=None):
    with Image.open(io.BytesIO(data)) as im:
        _need(im.format == _EXTENSIONS["image"].get(suffix) and getattr(im, "n_frames", 1) == 1,
              "not a supported still image")
        _need(0 < im.width * im.height <= 32 * 1024 * 1024, "image exceeds pixel limit")
        if record is not None:
            _need(im.width == record.get("width", im.width) and im.height == record.get("height", im.height),
                  "asset dimensions differ from asset plan")
        im.load()
        return display_size(im)


def _asset_bytes(root, record):
    path = _asset_path(root, record)
    data = _read(path, _MAX_IMAGE)
    _need(_digest(data) == record["sha256"].lower(), f"asset changed: {record['binding']}")
    _check_image(data, path.suffix.lower(), record)
    return data


def _qwen_groups(graph):
    """Normalize official dotted API ports and our earlier internal map for validation."""
    for node in graph.values():
        if _obj(node, "workflow node").get("class_type") != "TextEncodeQwenImage21":
            continue
        fields = _obj(node.get("inputs"), "Qwen inputs")
        dotted = [field for field in fields if field.startswith("images.")]
        if dotted:
            _need("images" not in fields, "mixed Qwen reference port styles")
            fields["images"] = {name.split(".", 1)[1]: fields.pop(name) for name in dotted}
        if "images" not in fields:
            fields["images"] = {}  # zero-slot template is permitted only if the live schema agrees


def _qwen_wire(graph):
    # Upstream comfy_api/latest/_io.py Autogrow._expand_schema_for_dynamic
    # looks for dotted slot keys in the API prompt, then reconstructs a dict for execute().
    for node in graph.values():
        if node["class_type"] == "TextEncodeQwenImage21":
            fields = node["inputs"]
            for name, link in fields.pop("images").items():
                fields["images." + name] = link


def _video_start_checks(graph, sink, assets, binds):
    """Prove the approved source actually drives the selected video's opening.

    The proof is intentionally narrow: a direct image sequence, or a recognized
    Wan conditioning/sampling chain. A connected input or a coincidental image
    elsewhere in a graph is not evidence of its opening-frame intent.
    """
    failure = "video source must drive the actual first frame via a supported CreateVideo or Wan start_image path"
    source = binds.get("source", {}).get("node")
    _need("source" in assets and source and graph[source]["class_type"] == "LoadImage", failure)

    def through_images(link, *, batch=False):
        # A sequence's first image comes from ImageBatch.image1, never image2.
        # Only these spatial transforms preserve the order of image batches.
        transforms = {"ImageScale": "image", "ImageScaleBy": "image", "ImageCrop": "image"}
        if batch:
            transforms["ImageBatch"] = "image1"
        while isinstance(link, list):
            nid, slot = link
            if slot != 0:
                return None
            port = transforms.get(graph[nid]["class_type"])
            if port is None:
                return nid
            link = graph[nid]["inputs"].get(port)
        return None

    video = graph[sink]["inputs"].get("video")
    _need(isinstance(video, list) and video[1] == 0 and graph[video[0]]["class_type"] == "CreateVideo", failure)
    first = through_images(graph[video[0]]["inputs"].get("images"), batch=True)
    if first == source:
        return
    _need(first and graph[first]["class_type"] in {"VAEDecode", "VAEDecodeTiled"}, failure)
    latent = graph[first]["inputs"].get("samples")
    samplers = []
    # Support multiple sampling stages only if each retains the same first-frame
    # conditioning. Slot 2 alone is insufficient: upstream Wan uses the source
    # through the conditioning outputs (0 and 1), not through its empty latent.
    while isinstance(latent, list) and latent[1] == 0 and graph[latent[0]]["class_type"] in {"KSampler", "KSamplerAdvanced"}:
        fields = graph[latent[0]]["inputs"]
        samplers.append(fields)
        latent = fields.get("latent_image")
    _need(samplers and isinstance(latent, list) and latent[1] == 2
          and graph[latent[0]]["class_type"] in {"WanImageToVideo", "WanFirstLastFrameToVideo"}, failure)
    wan = latent[0]
    _need(through_images(graph[wan]["inputs"].get("start_image")) == source, failure)
    # Fail closed for unknown transformations of this conditioning: do not claim
    # the start image is used when the sampler reads unrelated conditioning.
    _need(all(fields.get("positive") == [wan, 0] and fields.get("negative") == [wan, 1] for fields in samplers),
          failure)


def _graph_checks(graph, out, binds, assets):
    _need(graph and len(graph) <= 1024, "empty or oversized API graph")
    sink = _text(out.get("node"), "output.node")
    kind = _text(out.get("media_type"), "output.media_type")
    key = _text(out.get("key"), "output.key")
    _need(sink in graph, "unknown output node")
    edges = {}
    classes = set()
    for nid, node in graph.items():
        _text(nid, "node id")
        cls = _obj(node, "node").get("class_type")
        _need(isinstance(cls, str) and cls in _VISUAL, f"unsupported non-local or non-visual node: {cls}")
        classes.add(cls)
        fields = _obj(node.get("inputs"), "node inputs")
        _need(not any(re.search(r"audio|speech|soundtrack", k, re.I) for k in fields), "non-visual input")
        if cls in _OUTPUT:
            _need(nid == sink and kind == _OUTPUT[cls][0] and key in _OUTPUT[cls][1], "output declaration mismatch")
            _need(isinstance(fields.get("filename_prefix"), str), "output node must expose filename_prefix")
        edges[nid] = set()
        for field, v in fields.items():
            if isinstance(v, list):
                _need(len(v) == 2 and isinstance(v[0], str) and v[0] in graph
                      and type(v[1]) is int and v[1] >= 0, f"invalid graph link {nid}.{field}")
                edges[nid].add(v[0])
            elif isinstance(v, dict):
                # Exact nested reference-map convention of _build_single_keyframe_task, not
                # a general embedded graph: arbitrary dicts may hide unreviewed links.
                _need(cls == "TextEncodeQwenImage21" and field == "images" and len(v) <= 16,
                      f"unsupported nested graph input {nid}.{field}")
                _need(set(v) == {f"image_{i}" for i in range(1, len(v) + 1)}, "invalid Qwen reference slots")
                for name, ref in v.items():
                    _need(isinstance(ref, list) and len(ref) == 2 and isinstance(ref[0], str)
                          and ref[0] in graph and type(ref[1]) is int and ref[1] == 0
                          and _obj(graph[ref[0]], "reference loader").get("class_type") == "LoadImage",
                          f"Qwen reference slot {name} requires LoadImage output 0")
                    edges[nid].add(ref[0])
            elif isinstance(v, str) and field.endswith(("_name", "_file")):
                _relative(v)  # no URLs, traversal or absolute model paths
    _need(graph[sink]["class_type"] in _OUTPUT, "unsupported output node")
    visited, active = set(), set()
    def visit(nid):
        _need(nid not in active, "graph contains a cycle")
        if nid not in visited:
            active.add(nid)
            for upstream in edges[nid]:
                visit(upstream)
            active.remove(nid)
            visited.add(nid)
    visit(sink)
    _need(visited == set(graph), "unused or disconnected nodes in workflow")
    _need(set(assets) <= set(binds), "workflow lacks requested asset binding: " + str(sorted(set(assets) - set(binds))))
    bound = set()
    for label, binding in binds.items():
        _obj(binding, "workflow binding")
        nid, field = binding.get("node"), binding.get("input")
        _need(isinstance(nid, str) and nid in graph and isinstance(field, str)
              and field in graph[nid]["inputs"], f"unknown binding target: {label}")
        _need((nid, field) not in bound, "duplicate binding target")
        _need(not isinstance(graph[nid]["inputs"][field], list), "binding would replace a graph link")
        bound.add((nid, field))
        cls = graph[nid]["class_type"]
        if label in assets:
            _need(cls in _LOAD and field == "image", f"asset {label} must bind to a local image loader")
            if label == "mask":
                _need(cls == "LoadImageMask" and graph[nid]["inputs"].get("channel") == "red",
                      "mask requires LoadImageMask with red channel (white=edit)")
        else:
            _need(label in _SCALARS, f"workflow requires unavailable binding: {label}")
            if label in _CONTROL_SCALARS:
                _need(cls == "ZImageFunControlnet" and field == _CONTROL_SCALARS[label],
                      f"invalid Fun ControlNet scalar binding {label} -> {cls}.{field}")
                continue
            # Avoid treating text or numeric bindings as model paths, filenames, or enum values.
            permitted = {"prompt": {"text", "prompt", "positive_prompt"},
                         "negative_prompt": {"text", "negative_prompt"}, "seed": {"seed", "noise_seed"},
                         "width": {"width"}, "height": {"height"}, "frames": {"length", "frames", "num_frames"},
                         "fps": {"fps", "frame_rate"}, "duration": {"duration"}}
            _need(field in permitted[label], f"invalid scalar binding {label} -> {field}")
    def signal_from(value, loader, transforms):
        # Follow only the actual signal input of recognized spatial transforms.
        while isinstance(value, list):
            nid, slot = value
            if nid == loader:
                return slot == 0
            port = transforms.get(graph[nid]["class_type"])
            if slot != 0 or not port:
                return False
            value = graph[nid]["inputs"].get(port)
        return False

    validate_krea_graph(graph, out, binds, assets)
    fun_controls = validate_control_graph(graph, out, binds, assets)
    for key in set(assets).intersection({"pose","depth","canny","mask"}):
        if key in fun_controls:
            continue
        if key == "mask":
            consumers = {"VAEEncodeForInpaint", "InpaintModelConditioning", "SetLatentNoiseMask",
                         "ImageCompositeMasked", "LatentCompositeMasked"}
            field, transforms = "mask", {"GrowMask":"mask", "FeatherMask":"mask", "CropMask":"mask"}
        else:
            consumers = {"ControlNetApply", "ControlNetApplyAdvanced"}
            field, transforms = "image", {"ImageScale":"image", "ImageScaleBy":"image", "ImageCrop":"image"}
        _need(any(nd["class_type"] in consumers and nd["inputs"].get("strength", 1) != 0
                  and signal_from(nd["inputs"].get(field), binds[key]["node"], transforms)
                  for nd in graph.values()), f"{key} not connected to an active {field} conditioning/edit input")
    for nid,node in graph.items():
        if node["class_type"] in _LOAD:
            _need((nid, "image") in bound, "unbound external visual input")
    if kind == "video":
        _video_start_checks(graph, sink, assets, binds)
    return sorted(classes)


def _save_video_live_inputs(fields, required, optional):
    """Validate only SaveVideo's V3 choices; leave older API schemas unchanged."""
    dynamic = "COMFY_DYNAMICCOMBO_V3"
    format_schema = required.get("format")
    if not isinstance(format_schema, (list, tuple)) or not format_schema or format_schema[0] != dynamic:
        return fields, required, optional

    fields = fields.copy()
    if "codec" in fields:
        _need("format.codec" not in fields, "SaveVideo codec specified twice")
        # Older API graphs use a top-level codec. Validate it within the
        # selected format, then submit the V3 path the server expects.
        fields["format.codec"] = fields.pop("codec")
    groups = {"required": {}, "optional": {}}
    selectors = {"format", "format.codec", "format.codec.encoding"}

    def expand(inputs, prefix=""):
        for group in groups:
            for name, schema in _obj(inputs.get(group, {}), "SaveVideo input schema").items():
                path = prefix + name
                _need(path not in groups["required"] and path not in groups["optional"],
                      f"duplicate SaveVideo input schema: {path}")
                if prefix:
                    _need(path in selectors or path == "format.codec.encoding.crf",
                          f"unsupported SaveVideo dynamic input: {path}")
                    _need(not isinstance(fields.get(path), (list, dict)),
                          f"SaveVideo dynamic input must be literal: {path}")
                _need(isinstance(schema, (list, tuple)) and schema, f"invalid schema for SaveVideo.{path}")
                if path not in selectors:
                    groups[group][path] = schema
                    continue
                _need(schema[0] == dynamic and len(schema) > 1, f"invalid selector schema for SaveVideo.{path}")
                options = _obj(schema[1], "SaveVideo selector schema").get("options")
                _need(isinstance(options, (list, tuple)) and options, f"missing SaveVideo options for {path}")
                branches = {}
                for option in options:
                    key = _text(_obj(option, "SaveVideo option").get("key"), "SaveVideo option key")
                    _need(key not in branches, f"duplicate SaveVideo option for {path}: {key}")
                    branches[key] = _obj(option.get("inputs"), "SaveVideo option inputs")
                groups[group][path] = [tuple(branches)]
                if path in fields:
                    value = fields[path]
                    _need(isinstance(value, str) and value in branches,
                          f"SaveVideo.{path}: configured option not installed")
                    expand(branches[value], path + ".")

    # The V3 server advertises a hidden top-level codec for older frontends,
    # but this route accepts only one codec and applies format-specific options.
    expand({"required": required, "optional": {k: v for k, v in optional.items() if k != "codec"}})
    return fields, groups["required"], groups["optional"]


def _live_checks(caps, graph):
    _obj(caps, "ComfyUI /object_info")
    validate_control_capabilities(caps, graph)
    for nid, node in graph.items():
        cls = node["class_type"]
        info = _obj(caps.get(cls), f"missing ComfyUI capability {cls}")
        groups = _obj(info.get("input"), f"invalid /object_info for {cls}")
        req = _obj(groups.get("required", {}), f"{cls}.required")
        opt = _obj(groups.get("optional", {}), f"{cls}.optional")
        fields = node["inputs"]
        if cls == "SaveVideo":
            fields, req, opt = _save_video_live_inputs(fields, req, opt)
        _need(set(req) <= set(fields), f"{cls} missing required server input: {sorted(set(req)-set(fields))}")
        _need(set(fields) <= (set(req) | set(opt)), f"{cls} has unsupported input: {sorted(set(fields)-set(req)-set(opt))}")
        if cls in _OUTPUT:
            _need(info.get("output_node") is True, f"{cls} is not a server output node")
        for field,value in fields.items():
            schema = (req | opt)[field]
            _need(isinstance(schema, (list, tuple)) and schema, f"invalid schema for {cls}.{field}")
            target = schema[0]
            if isinstance(value, list):
                parent_cls = graph[value[0]]["class_type"]
                parent = _obj(caps.get(parent_cls), f"missing ComfyUI capability {parent_cls}")
                types = parent.get("output")
                _need(isinstance(types, (list, tuple)) and value[1] < len(types), f"missing output slot for {parent_cls}")
                _need(isinstance(target, str) and (target == "*" or types[value[1]] == "*"
                      or types[value[1]] in target.split(",")), f"incompatible graph link: {cls}.{field}")
            elif isinstance(value, dict):
                _need(target == "COMFY_AUTOGROW_V3" and len(schema) > 1 and isinstance(schema[1], dict),
                      "server lacks Qwen Autogrow V3 reference ports")
                template = _obj(schema[1].get("template"), "Qwen Autogrow template")
                names, minimum = template.get("names"), template.get("min")
                socket = _obj(_obj(template.get("input"), "Autogrow input").get("required"),
                              "Autogrow required input").get("image")
                _need(isinstance(names, list) and all(isinstance(n, str) for n in names)
                      and type(minimum) is int and 0 <= minimum <= len(value)
                      and set(names[:minimum]) <= set(value) <= set(names)
                      and isinstance(socket, (list,tuple)) and socket and socket[0] == "IMAGE",
                      "server Qwen reference slots cannot accept requested images")
                for loader, slot in value.values():
                    outputs = _obj(caps.get(graph[loader]["class_type"]), "missing reference loader").get("output")
                    _need(isinstance(outputs, (list, tuple)) and len(outputs) > slot and outputs[slot] == "IMAGE",
                          "server loader lacks required Qwen IMAGE output")
            elif cls in _LOAD and field == "image":
                # File lists precede uploads: check port *kind*, not membership.
                valid_file_list = isinstance(target, (list, tuple)) and all(isinstance(v, str) for v in target)
                valid_combo = (target == "COMBO" and len(schema) > 1 and isinstance(schema[1], dict)
                               and isinstance(schema[1].get("options"), (list, tuple))
                               and all(isinstance(v,str) for v in schema[1]["options"]))
                _need(valid_file_list or valid_combo, "server loader lacks image filename selector")
            elif isinstance(target, (list, tuple)):
                _need(value in target, f"{cls}.{field}: configured model/option not installed")
            elif target == "COMBO" and len(schema) > 1 and isinstance(schema[1], dict) and "options" in schema[1]:
                _need(isinstance(schema[1]["options"], (list, tuple)) and value in schema[1]["options"],
                      f"{cls}.{field}: configured option not installed")
            elif target in ("INT", "FLOAT", "STRING", "BOOLEAN"):
                valid = (type(value) is int if target == "INT" else type(value) in (int,float) and math.isfinite(value)
                         if target == "FLOAT" else isinstance(value,str) if target == "STRING" else type(value) is bool)
                _need(valid, f"invalid scalar type at {cls}.{field}")
                if target in ("INT","FLOAT") and len(schema) > 1 and isinstance(schema[1], dict):
                    _need(schema[1].get("min", -math.inf) <= value <= schema[1].get("max", math.inf),
                          f"scalar outside server range: {cls}.{field}")
            else:
                raise ValueError(f"unsupported literal port type at {cls}.{field}: {target}")
        if cls == "SaveVideo":
            node["inputs"] = fields


def _scalar(label, project, shot, settings, timing, default=None):
    if label in _CONTROL_SCALARS:
        value = settings.get(label, shot.get(label, project["production"].get(label, default)))
        _need(type(value) in (int, float) and math.isfinite(value), f"invalid {label}")
        return value
    if label in ("frames", "fps", "duration"):
        return timing[label]
    if label == "prompt":
        return _text(settings.get("prompt", shot.get("keyframe_t2i_prompt")), "visual prompt")
    if label == "negative_prompt":
        return _text(settings.get(label, project.get(label)), "negative_prompt")
    value = settings.get(label, shot.get(label, project["production"].get(label)))
    if label == "seed" and value is None:
        value = int(_canonical({"shot_id": shot["shot_id"], "title": project.get("title", "")})[:12], 16)
    _need(type(value) is int and (value >= 0 if label == "seed" else value > 0), f"invalid {label}")
    return value


def _check_previs_controls(root, project, shot, assets):
    """Revalidate reserved previs controls at the route boundary, even with a cached asset plan."""
    from core.director.previs.binding import verify_previs_binding, _reserved

    def raw_path(spec):
        return spec.get("path") if isinstance(spec, dict) else spec

    def in_namespace(raw):
        if not isinstance(raw, str):
            return False
        if _reserved(PureWindowsPath(raw).parts):
            return True
        try:
            return _reserved(_contained(root, raw).relative_to(root).parts)
        except (ValueError, OSError, RuntimeError):
            return False  # Existing ordinary-path validation remains in charge.

    settings = shot.get("production", {}).get("assets", {})
    controls = settings.get("controls", {}) if isinstance(settings, dict) else {}
    for label in ("pose", "depth", "canny"):
        record = assets.get(label, {})
        spec = controls.get(label) if isinstance(controls, dict) else None
        raw = raw_path(spec)
        if not (any(k in record for k in ("previs_intent_sha256", "previs_manifest_sha256"))
                or in_namespace(record.get("path")) or in_namespace(raw)):
            continue
        _need(isinstance(spec, dict) and isinstance(raw, str),
              f"{label}: previs control requires its current explicitly approved spec")
        verified = verify_previs_binding(root, raw, _contained(root, raw), spec, label, project, shot)
        _need(verified is not None and all(record.get(k) == verified[k2] for k, k2 in (
            ("path", "path"), ("sha256", "sha256"), ("width", "width"), ("height", "height"),
            ("previs_intent_sha256", "intent_sha256"), ("previs_manifest_sha256", "manifest_sha256"))),
            f"{label}: cached previs control differs from current intent or manifest; re-plan and approve again")


def _independent_camera_negative(graph, link, positive_encoder):
    """Only accept negative-conditioning ports whose text is known to be independent.

    Unknown/combined conditioning can transitively carry the edited positive
    encoder. Fail closed on it for opted-in still direction; ordinary routes
    retain their existing graph rules.
    """
    if not isinstance(link, list):
        return False
    nid, slot = link  # _graph_checks has already validated graph links.
    node = graph[nid]
    fields = node["inputs"]
    if node["class_type"] == "TextEncodeQwenImage21":
        return slot == 1 and isinstance(fields.get("negative_prompt"), str)
    return (nid != positive_encoder and slot == 0 and node["class_type"] == "CLIPTextEncode"
            and isinstance(fields.get("text"), str))


def _prepare(project, shot, project_dir, asset_plan, capabilities, *, _flow_snapshot=None, _image_contracts=None,
             _asset_snapshot=None, _director_snapshot=None):
    sid = shot.get("shot_id") if isinstance(shot, dict) else None
    plan = {"schema_version": 1, "shot_id": sid, "status": "blocked", "workflow_id": None,
            "workflow_type": None, "media_type": None, "category": None, "reason": None, "route_id": None,
            "timing": None, "estimate": _estimate({}), "capability_status": "unchecked",
            "required_nodes": [], "verified_nodes": [], "blocked_reasons": []}
    try:
        root = Path(project_dir).resolve(strict=True)
        prod = _obj(_obj(project, "project").get("production", {}), "project.production")
        _need(prod.get("enabled") is True, "production route is not explicitly enabled")
        _need(type(sid) is int and sid > 0, "shot_id must be a positive integer")
        st = _obj(shot.get("production", {}), "shot.production")
        from . import director_phase, director_video
        director = director_phase.settings(project)
        camera = normalize_camera(st["camera"]) if "camera" in st else None
        category, reason = _classify(project, shot, prod, st)
        plan.update(category=category, reason=reason, timing=_timing(project, shot, prod, st))
        continuity = None
        current = next(s for s in project.get("shots", [shot]) if s["shot_id"] == sid)
        current_settings = current.get("production")
        locked = isinstance(current_settings, dict) and "continuity" in current_settings
        if locked or "continuity" in st or "continuity" in _obj(asset_plan, "asset plan"):
            _need(current == shot, "continuity requires the current shot from project.shots; re-plan and approve")
            from .assets import plan_assets
            fresh = plan_assets(project, shot, root)
            _need(fresh.get("continuity") is not None and fresh["status"] == "ready",
                  "continuity input cannot be revalidated: " + "; ".join(fresh["blocked_reasons"]))
            _need(fresh == asset_plan, "continuity asset plan differs from current inputs; re-plan and approve")
            continuity = fresh["continuity"]
        task_gate = None
        if "asset_tasks" in prod:
            from core.asset_tasks.gate import shot_gate
            task_gate = (shot_gate(project, shot, root, asset_plan, _snapshot=_asset_snapshot)
                         if _asset_snapshot is not None else shot_gate(project, shot, root, asset_plan))
            if task_gate is not None:
                plan["asset_task_gate"] = task_gate
                _need(task_gate["status"] == "ready", "asset task dependencies blocked: " + "; ".join(task_gate["blocked_reasons"]))
                from .assets import plan_assets
                _need(plan_assets(project, shot, root) == asset_plan,
                      "asset task route requires current actual asset bindings; re-plan and approve")
        flow_evidence = None
        intent = None
        if "flow" in prod:
            from core.asset_tasks.flows import flow_intent
            intent = _flow_snapshot if _flow_snapshot is not None else flow_intent(project,root)
            if intent is not None:
                flow_evidence = {"mode": intent.get("mode"), "formal_ready":intent.get("formal_ready"),
                                 "intent_sha256":_canonical(intent)}
                plan["production_flow"] = flow_evidence
                _need(intent.get("formal_ready") is True, "editorial flow blocked: " + "; ".join(intent.get("blocked_reasons",[])))
        if director and intent and intent.get("timeline_id"):
            current = next(item for item in intent["timeline"]["shots"] if item["shot_id"] == sid)
            hz = intent["timeline"]["fps"]
            begin, end = current["start_frame"], current["end_frame"]
            notes = [{"label": m["label"], "frame": m["frame"], "offset_frame": m["frame"] - begin}
                     for m in intent["timeline"]["markers"] if begin <= m["frame"] < end]
            plan["timing"] = {"fps": hz, "start_frame": begin, "end_frame": end,
                              "duration": (end - begin) / hz, "frames": end - begin, "markers": notes}
        if director and director["phase"] == "video":
            snapshot = _director_snapshot or director_phase.frame_snapshot(root, project, director)
            source = director_phase.chosen_source(root, shot, asset_plan, snapshot, intent)
            return director_video.prepare_route(root, project, shot, st, director, plan, source, camera,
                                                capabilities, intent)
        routes = _obj(prod.get("routes", {}), "routes")
        wid = _text(st["workflow"] if "workflow" in st else routes.get(category, routes.get("default")),
                    "registered workflow for " + category)
        plan["workflow_id"] = wid
        wf = _obj(_obj(prod.get("workflows"), "workflows").get(wid), "workflow " + wid)
        version = _text(wf.get("version"), "workflow version")
        graph_path = _contained(root, wf.get("path"))
        _need(graph_path.suffix.lower() == ".json", "workflow must be an API JSON file")
        data = _read(graph_path, 2 << 20)
        pin = _text(wf.get("sha256"), "workflow sha256").lower()
        _need(_HASH.fullmatch(pin) and _digest(data) == pin, "workflow SHA-256 mismatch; review and re-pin graph")
        graph = _obj(json.loads(data.decode("utf-8-sig")), "API graph")
        assets = _binding_assets(asset_plan, sid)
        _check_previs_controls(root, project, shot, assets)
        binds, out = _obj(wf.get("bindings"), "workflow bindings"), _obj(wf.get("output"), "workflow output")
        if director:
            _need(out.get("media_type") == "image", "首帧阶段只能用已登记的静帧工作流")
            from core.asset_tasks.render import _requires_qwen_research
            if _requires_qwen_research(graph):
                _need(st.get("workflow") == wid and director.get("qwen_research_only") is True,
                      "Qwen 2.1 只允许明示的研究镜头路线；不会用旧 Qwen 默认图代替主力模型")
            if (project.get("character_ref_image") or (root / "character_ref.png").is_file()
                    or project.get("character_anchor")) and shot.get("no_anchor") is not True:
                _need(any(item.get("asset_id") in (shot.get("cast") or []) for item in asset_plan.get("refs", [])),
                      "旧全局定妆/人物锚点不会隐式使用；请登记批准的角色参考并明确 cast，空镜用 no_anchor:true")
        _qwen_groups(graph)
        classes = _graph_checks(graph, out, binds, assets)
        masked_repair = out["media_type"] == "image" and {"source", "mask"} <= assets.keys()
        sizes = {}
        for label, record in assets.items():
            asset_data = _asset_bytes(root, record)
            if masked_repair and label in ("source", "mask"):
                sizes[label] = qwen_visual.check_repair_input(asset_data, label)
            elif _image_contracts is not None and out["media_type"] == "image":
                with Image.open(io.BytesIO(asset_data)) as image:
                    sizes[label] = display_size(image)
        if masked_repair:
            _need(sizes["source"] == sizes["mask"], "masked repair source and mask dimensions must match")
        for label, loc in binds.items():
            if label not in assets and not (out["media_type"] == "image" and label == "negative_prompt"):
                fields = graph[loc["node"]]["inputs"]
                fields[loc["input"]] = _scalar(label, project, shot, st, plan["timing"], fields[loc["input"]])
        if out["media_type"] == "image":
            apply_still_prompts(graph, binds, project, shot, st, turbo=is_z_image_graph(graph) or is_krea_graph(graph))
        camera_suffix = ""
        if camera is not None:
            camera_suffix = still_direction(st["camera"]) if out["media_type"] == "image" else ""
            plan["director_camera"] = {"camera": camera, "mode": "review_only", "approved_prompt": None}
        continuity_suffix = still_continuity(continuity) if continuity is not None else ""
        if camera_suffix or continuity_suffix:
            loc = _obj(binds.get("prompt"), "director still prompt binding")
            nid, field = loc["node"], loc["input"]
            cls = graph[nid]["class_type"]
            _need((cls, field) in {("TextEncodeQwenImage21", "prompt"), ("CLIPTextEncode", "text")},
                  "director still prompt must bind a supported positive text encoder")
            samplers = [n["inputs"] for n in graph.values() if n["class_type"] in {"KSampler", "KSamplerAdvanced"}]
            _need(samplers and all(s.get("positive") == [nid, 0] for s in samplers),
                  "director still prompt must drive positive sampling")
            _need(all(_independent_camera_negative(graph, s.get("negative"), nid) for s in samplers),
                  "director still prompt requires independent negative conditioning (direct Qwen output 1 "
                  "or separate CLIPTextEncode output 0)")
            graph[nid]["inputs"][field] += "\n" + "\n".join(filter(None, (camera_suffix, continuity_suffix)))
        prove_refs = task_gate is not None and bool(task_gate.get("reference_task_ids"))
        qwen_visual.configure(graph, binds, assets, out, continuity=continuity is not None,
                              require_all_refs=prove_refs)
        if prove_refs:
            prompt = binds["prompt"]
            plan["asset_task_gate"]["approved_reference_prompt"] = graph[prompt["node"]]["inputs"][prompt["input"]]
        if camera_suffix:
            plan["director_camera"].update(mode="still_prompt", approved_prompt=graph[nid]["inputs"][field])
        if continuity is not None:
            prompt = binds["prompt"]
            plan["continuity"] = {"reference_status": "bound",
                                  "approved_prompt": graph[prompt["node"]]["inputs"][prompt["input"]]}
        # Recheck the actual populated strength and sampling interval, not only template defaults.
        validate_krea_graph(graph, out, binds, assets)
        validate_control_graph(graph, out, binds, assets)
        validate_control_canvas(graph, assets, out)
        plan.update(media_type=out["media_type"], workflow_type=out["media_type"],
                    workflow_version=version, workflow_sha256=pin, required_nodes=classes, estimate=_estimate(wf))
        plan["route_id"] = _canonical({"schema_version": 1, "shot_id": sid, "category": category, "workflow_id": wid,
                                       "workflow": wf, "graph": graph, "assets": assets, "timing": plan["timing"],
                                       **({"director_camera": camera} if camera is not None else {}),
                                       **({"continuity": continuity} if continuity is not None else {}),
                                       **({"asset_task_gate": task_gate} if task_gate is not None else {}),
                                       **({"production_flow": flow_evidence} if flow_evidence is not None else {})})
        if capabilities is not None:
            plan["capability_status"] = "incompatible"
            _live_checks(capabilities, graph)
            plan.update(capability_status="checked", verified_nodes=classes)
        if _image_contracts is not None and out["media_type"] == "image":
            _image_contracts[sid] = {"stage": "candidate", "canvas": expected_canvas(graph, out, binds, sizes)}
            if masked_repair:
                _image_contracts[sid]["repair"] = (assets["source"], assets["mask"])
        plan["status"] = "ready"
        return plan, (root, graph, binds, assets, out)
    except _ERRORS as exc:
        plan["blocked_reasons"].append(str(exc))
        return plan, None


def plan_route(project, shot, project_dir, asset_plan, capabilities=None, *, _flow_snapshot=None,
               _image_contracts=None, _asset_snapshot=None, _director_snapshot=None):
    """Deterministic plan. Without a supplied /object_info snapshot capabilities remain unchecked."""
    return _prepare(project, shot, project_dir, asset_plan, capabilities, _flow_snapshot=_flow_snapshot,
                    _image_contracts=_image_contracts, _asset_snapshot=_asset_snapshot,
                    _director_snapshot=_director_snapshot)[0]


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
    from core.media.utils import ffprobe_bin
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


def execute_route(project, shot, project_dir, asset_plan, *, client=None, expected_route_id=None, asset_namespace=None):
    """Render one candidate using the approved route; never retry a POST or overwrite an existing take."""
    result = {"schema_version": 1, "status": "blocked", "shot_id": shot.get("shot_id") if isinstance(shot, dict) else None,
              "workflow_id": None, "route_id": None, "job_id": None, "prompt_id": None,
              "render_id": None, "attempts": 0, "blocked_reasons": []}
    started = time.monotonic()
    try:
        contracts = {}
        offline, compiled = _prepare(project, shot, project_dir, asset_plan, None, _image_contracts=contracts)
        result.update(workflow_id=offline["workflow_id"], route_id=offline["route_id"])
        _need(compiled is not None, "; ".join(offline["blocked_reasons"]))
        _need(expected_route_id is None or offline["route_id"] == expected_route_id,
              "route differs from approved plan; re-plan before rendering")
        root, graph, binds, assets, out = compiled
        _need(graph is not None, "本镜需要经过同一导演审批的严格音频 Pika take；不能用静音路线代替")

        def revalidate_reviewed_inputs():
            # The direct API may wait on client IO; a prior plan or frozen
            # upload snapshot is not evidence that a lock is still approved.
            if "asset_task_gate" in offline or "production_flow" in offline:
                from core.asset_tasks.gate import load_project
                _, on_disk, _ = load_project(root)
                _need(on_disk == project, "asset/flow project changed on disk; re-plan and approve")
            if "continuity" in offline or "asset_task_gate" in offline or "production_flow" in offline:
                current, checked = _prepare(project, shot, project_dir, asset_plan, None)
                _need(checked is not None, "reviewed input revalidation failed: " + "; ".join(current["blocked_reasons"]))
                _need(current["route_id"] == offline["route_id"],
                      "reviewed input route changed during dispatch; re-plan and approve")

        base = _candidate_base(root, result["shot_id"], asset_namespace)
        _need(asset_namespace is None or out["media_type"]=="image", "asset tasks only allow still-image workflows")
        api = client if client is not None else LocalVisualClient()
        # Check once on each dispatch; a plan made on another host/earlier run
        # is never proof of available models, accepted inputs or node classes.
        if offline.get("render_mode") in ("h3-director-i2v", "h3-director-fl2va"):
            from .director_video import live_checks
            live_checks(api.capabilities(), graph)
        else:
            _live_checks(api.capabilities(), graph)
        render_id = uuid.uuid4().hex
        result.update(render_id=render_id, workflow_sha256=offline["workflow_sha256"],
                      workflow_version=offline["workflow_version"], verified_nodes=offline["required_nodes"],
                      capability_status="checked", timing=offline["timing"], estimate=offline["estimate"])
        # Freeze approved bytes and validate all of them before the *first* upload.
        # Distinct random filenames avoid conflicts with existing ComfyUI inputs.
        with tempfile.TemporaryDirectory(prefix="visual-job-") as tmp:
            staged = {}
            for label, record in assets.items():
                suffix = _asset_path(root, record).suffix.lower()
                path = Path(tmp) / f"{render_id}_{label}{suffix}"
                path.write_bytes(_asset_bytes(root, record))
                staged[label] = path
            revalidate_reviewed_inputs()
            for label, path in staged.items():
                name = api.upload_image(path)
                _need(isinstance(name, str) and _relative(name).name == name and "[" not in name and "]" not in name,
                      "invalid uploaded image name")
                loc = binds[label]
                graph[loc["node"]]["inputs"][loc["input"]] = name
            output_inputs = graph[out["node"]]["inputs"]
            if "filename_prefix" in output_inputs:
                output_inputs["filename_prefix"] = "production_" + render_id
            _qwen_wire(graph)
            revalidate_reviewed_inputs()
            result.update(status="failed", attempts=1)  # once submission starts a job may exist, even on timeout
            job = _text(api.submit(graph), "ComfyUI prompt_id")
            result.update(job_id=job, prompt_id=job)
            _need(re.fullmatch(r"[\w-]{1,128}", job) is not None, "invalid ComfyUI prompt_id")
            hist = _obj(api.wait(job), "job history")
            state = _obj(hist.get("status", {}), "job status")
            _need(state.get("status_str") in (None, "success") and state.get("completed", True) is True,
                  "workflow failed or not completed")
            outputs = _obj(hist.get("outputs"), "history.outputs")
            entries = _obj(outputs.get(out["node"]), "history output node").get(out["key"])
            _need(isinstance(entries, list) and len(entries) == 1, "expected exactly one candidate from declared output")
            entry = entries[0]
            kind = out["media_type"]
            suffix = _output_entry(entry, kind)
            data = api.read_output(entry)
            _need(isinstance(data, bytes) and 0 < len(data) <= _MAX_OUTPUT, "invalid candidate bytes or size")
            if kind == "image":
                _need(len(data) <= _MAX_IMAGE, "candidate exceeds still image size limit")
                actual = _check_image(data, suffix)
                contract = contracts[result["shot_id"]]
                require_canvas(actual, contract["canvas"])
                result["canvas_verification"] = {"actual": list(actual), "expected": contract["canvas"],
                                                 "status": "verified" if contract["canvas"] else "unproven"}
                if "repair" in contract:
                    qwen_visual.verify_repair_pixels(data, staged["source"], staged["mask"])
            else:
                staged_video = Path(tmp) / ("candidate" + suffix)
                staged_video.write_bytes(data)
                _silent_video(staged_video, suffix)
            base = _candidate_base(root, result["shot_id"], asset_namespace)
            revalidate_reviewed_inputs()
            folder = base / render_id
            folder.mkdir(parents=True, exist_ok=False)
            target = folder / ("candidate" + suffix)
            with target.open("xb") as handle:
                handle.write(data)
            result.update(status="rendered", path=target.relative_to(root).as_posix(), sha256=_digest(data),
                          kind=kind, media_type=kind, size_bytes=len(data))
    except _ERRORS as exc:
        result["blocked_reasons"].append(str(exc))
    elapsed = round(time.monotonic() - started, 6)
    result.update(wall_seconds=elapsed, elapsed_seconds=elapsed)
    return result
