"""Validate local visual workflow graphs, including live ComfyUI capability schemas."""
from __future__ import annotations

import math
import re

from ..control_compat import CONTROL_NODES, validate_control_capabilities, validate_control_graph
from ..krea_visual import validate_krea_graph
from .inputs import _need, _obj, _relative, _text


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
_PRUNA_NODES = {"ManualSigmas", "KSamplerSelect", "SamplerCustom"}
_LOAD = {"LoadImage", "LoadImageMask"}
_OUTPUT = {"SaveImage": ("image", {"images"}), "SaveVideo": ("video", {"videos","images","gifs"})}
_CONTROL_SCALARS = {"control_strength": "strength", "control_start_percent": "start_percent",
                    "control_end_percent": "end_percent"}
_SCALARS = {"prompt", "negative_prompt", "seed", "width", "height", "frames", "fps", "duration"} | set(_CONTROL_SCALARS)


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


def _graph_checks(graph, out, binds, assets, *, pruna=False):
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
        _need(isinstance(cls, str) and (cls in _VISUAL or pruna and cls in _PRUNA_NODES), f"unsupported non-local or non-visual node: {cls}")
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
