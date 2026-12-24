"""Fail-closed native Qwen Image 2.1 and Z-Image-Turbo Fun contracts.

The local server's advertised entries prove node and named-file availability,
not the contents of a model file. Only published, reviewed filenames are used
by this built-in family; bring custom graphs through the legacy route separately.
"""

from __future__ import annotations

from pathlib import PureWindowsPath
import re


CONTROL_NODES = frozenset({"ModelPatchLoader", "ZImageFunControlnet"})
_KINDS = {"pose", "depth", "canny"}
_FUN = "ZImageFunControlnet"
_LOAD_PATCH = "ModelPatchLoader"
_MODULE = "comfy_extras.nodes_model_patch"
_PATCHES = {
    "qwen_image_2.1_fun_controlnet_union_int8_convrot.safetensors",
    "qwen_image_2.1_fun_controlnet_union_bf16.safetensors",
}
_Z_BASES = {"z_image_turbo_bf16.safetensors"}
_Z_PATCHES = {
    "Z-Image-Turbo-Fun-Controlnet-Union-2.1-lite-2602-8steps.safetensors",
    "Z-Image-Turbo-Fun-Controlnet-Union-2.1-2602-8steps.safetensors",
}
_BASES = {"qwen_image_2.1_bf16.safetensors"}
_VAES = {"qwen_image_2.1_vae_bf16.safetensors"}
# Exact encoder published by Comfy-Org/Qwen-Image-2.1 and present locally.
_ENCODERS = {"qwen3vl_8b_int8_convrot.safetensors"}
_SAMPLERS = {"KSampler", "KSamplerAdvanced"}
_APPLIERS = {"ControlNetApply", "ControlNetApplyAdvanced"}
_SD15 = re.compile(r"^control_v[0-9a-z]+_sd15_[a-z0-9_]+\.safetensors$")


def _need(ok, reason):
    if not ok:
        raise ValueError(reason)


def _safe_basename(value):
    if not isinstance(value, str) or not value:
        return None
    p = PureWindowsPath(value)
    if p.anchor or ".." in p.parts or any(":" in item or "\x00" in item for item in p.parts):
        return None
    return p.name


def _node(graph, link, classes):
    """Find a declared typed node's primary output; never follow literals."""
    if (isinstance(link, list) and len(link) == 2 and isinstance(link[0], str)
            and type(link[1]) is int and link[1] == 0):
        target = graph.get(link[0], {})
        if target.get("class_type") in classes:
            return target.get("inputs", {})
    return None


def _typed(graph, cls):
    return [(node_id, n["inputs"]) for node_id, n in graph.items() if n["class_type"] == cls]


def _upstream(graph, links):
    """Follow actual known graph links to find conditioning/model family evidence."""
    todo, seen = list(links), {}
    while todo:
        link = todo.pop()
        if not (isinstance(link, list) and len(link) == 2 and isinstance(link[0], str)):
            continue
        node_id = link[0]
        if node_id not in graph or node_id in seen:
            continue
        node = graph[node_id]
        seen[node_id] = node
        todo.extend(node.get("inputs", {}).values())
    return list(seen.values())


def _without_fun(graph):
    """Retain unknown legacy graphs; stop explicit SD1.5-to-Qwen mismatches."""
    for sampler in graph.values():
        if sampler["class_type"] not in _SAMPLERS:
            continue
        fields = sampler["inputs"]
        conditioning = _upstream(graph, (fields.get("positive"), fields.get("negative")))
        qwen = any(n["class_type"] == "TextEncodeQwenImage21" for n in conditioning)
        if not qwen:
            qwen = any(n["class_type"] == "UNETLoader"
                       and _safe_basename(n["inputs"].get("unet_name")) in _BASES
                       for n in _upstream(graph, (fields.get("model"),)))
        if not qwen:
            continue
        for node in conditioning:
            if node["class_type"] not in _APPLIERS:
                continue
            loader = _node(graph, node["inputs"].get("control_net"), {"ControlNetLoader"}) or {}
            name = _safe_basename(loader.get("control_net_name"))
            _need(not name or not _SD15.fullmatch(name.lower()),
                  "SD1.5 ControlNet is incompatible with Qwen Image 2.1; use its Fun Union patch")


def _sampling_path(graph, out, *, repair=False):
    """Require the patched sample to be the image actually sent to SaveImage."""
    save = _node(graph, [out.get("node"), 0], {"SaveImage"}) or {}
    image = save.get("images")
    if repair:
        composite = _node(graph, image, {"ImageCompositeMasked"}) or {}
        image = composite.get("source")
    decode = _node(graph, image, {"VAEDecode", "VAEDecodeTiled"}) or {}
    sampler = _node(graph, decode.get("samples"), _SAMPLERS) or {}
    return sampler, decode


def is_z_image_graph(graph):
    return any(_safe_basename(fields.get("unet_name")) in _Z_BASES
               for _, fields in _typed(graph, "UNETLoader"))


def is_z_image_repair(graph, assets):
    return set(assets) == {"source", "mask"} and is_z_image_graph(graph) and any(
        "inpaint_image" in fields for _, fields in _typed(graph, _FUN))


def _z_sampling(graph, sampler, decode, shifted_link, bindings):
    shift = _node(graph, shifted_link, {"ModelSamplingAuraFlow"}) or {}
    base = _node(graph, shift.get("model"), {"UNETLoader"}) or {}
    _need(_safe_basename(base.get("unet_name")) in _Z_BASES and shift.get("shift") == 3,
          "Z-Image-Turbo requires its base model and AuraFlow shift 3")
    vae = _node(graph, decode.get("vae"), {"VAELoader"}) or {}
    _need(_safe_basename(vae.get("vae_name")) == "ae.safetensors", "Z-Image requires AE VAE")
    pos, neg = sampler.get("positive"), sampler.get("negative")
    enc = _node(graph, pos, {"CLIPTextEncode"}) or {}
    negative = _node(graph, neg, {"CLIPTextEncode"}) or {}
    clip = _node(graph, enc.get("clip"), {"CLIPLoader"}) or {}
    _need(clip.get("type") == "lumina2" and _safe_basename(clip.get("clip_name")) == "qwen_3_4b.safetensors"
          and pos != neg and negative.get("clip") == enc.get("clip") and negative.get("text") == "",
          "Z-Image requires Lumina2 Qwen3 4B positive and separate empty negative")
    _need(bindings.get("prompt") == {"node": pos[0], "input": "text"},
          "Z-Image prompt must drive positive sampling")
    _need("negative_prompt" not in bindings, "Z-Image Turbo CFG 1 does not use negative prompts")
    _need(type(sampler.get("steps")) is int and sampler["steps"] == 8 and sampler.get("cfg") == 1
          and sampler.get("denoise") == 1 and sampler.get("sampler_name") == "res_multistep"
          and sampler.get("scheduler") == "simple", "Z-Image Turbo uses 8 steps, CFG 1 and res_multistep/simple")
    _need(_node(graph, sampler.get("latent_image"), {"EmptySD3LatentImage"}) is not None,
          "Z-Image requires EmptySD3LatentImage")


def validate_control_graph(graph, out, bindings, assets):
    """Return the controls proven active by the built-in Fun Union route.

    Caller must already have checked the graph's basic syntax, reachability and
    binding targets. Legacy conditioning routes keep their own signal checks.
    """
    funs, patches = _typed(graph, _FUN), _typed(graph, _LOAD_PATCH)
    if not funs and not patches:
        if is_z_image_graph(graph):
            _need(not assets and out.get("media_type") == "image",
                  "Z-Image plain still does not support reference assets; choose an explicit supported workflow")
            sampler, decode = _sampling_path(graph, out)
            _z_sampling(graph, sampler, decode, sampler.get("model"), bindings)
        else:
            _without_fun(graph)
        return set()
    _need(len(funs) == len(patches) == 1,
          "Fun ControlNet requires exactly one built-in patch loader and apply node")
    control = _KINDS & assets.keys()
    fun_id, fun = funs[0]
    repair = "inpaint_image" in fun
    if repair:
        _need(set(assets) == {"source", "mask"} and "image" not in fun,
              "native Fun repair needs exactly the approved source and mask, no extra references or controls")
    else:
        _need(len(control) == 1, "Fun ControlNet expects exactly one pose, depth or canny control map")
        _need(not {"source", "mask"} & assets.keys(), "use a separate repair workflow for masking/inpainting")
    patch_id, patch = patches[0]
    _need(out.get("media_type") == "image", "Fun ControlNet is an image workflow")
    z = is_z_image_graph(graph) or _safe_basename(patch.get("name")) in _Z_PATCHES
    family = "Z-Image-Turbo" if z else "Qwen Image 2.1"
    _need(set(patch) == {"name"} and fun.get("model_patch") == [patch_id, 0]
          and _safe_basename(patch.get("name")) in (_Z_PATCHES if z else _PATCHES),
          f"choose a supported {family} Fun Union model patch from models/model_patches")
    if z:
        _need(repair or set(assets) == control, "Z-Image Fun control cannot silently drop approved references")
    else:
        base = _node(graph, fun.get("model"), {"UNETLoader"}) or {}
        _need(_safe_basename(base.get("unet_name")) in _BASES,
              "Qwen Image 2.1 base diffusion model is required for the Fun Union patch")
        vae = _node(graph, fun.get("vae"), {"VAELoader"}) or {}
        _need(_safe_basename(vae.get("vae_name")) in _VAES,
              "Qwen Image 2.1 VAE is required for the Fun Union patch")
    if not repair:
        _need(not {"mask", "inpaint_image"} & fun.keys(),
              "use a separate repair workflow for masking/inpainting")
    strength = fun.get("strength")
    _need(type(strength) in (int, float) and 0 < strength <= 10,
          "Fun ControlNet strength must be positive")
    start, end = fun.get("start_percent", 0.0), fun.get("end_percent", 1.0)
    _need(type(start) in (int, float) and type(end) in (int, float) and 0 <= start < end <= 1,
          "Fun ControlNet sampling window must satisfy 0 <= start < end <= 1")
    if repair:
        src, mask = bindings.get("source", {}), bindings.get("mask", {})
        source_link, mask_link = [src.get("node"), 0], [mask.get("node"), 0]
        mask_fields = _node(graph, mask_link, {"LoadImageMask"}) or {}
        _need(src.get("input") == mask.get("input") == "image"
              and _node(graph, source_link, {"LoadImage"}) is not None
              and mask_fields.get("channel") == "red"
              and source_link != mask_link
              and fun.get("inpaint_image") == source_link and fun.get("mask") == mask_link,
              "native Fun repair must bind approved source and red-channel mask directly to the patch")
        save = _node(graph, [out.get("node"), 0], {"SaveImage"}) or {}
        composite = _node(graph, save.get("images"), {"ImageCompositeMasked"}) or {}
        _need(composite.get("destination") == source_link and composite.get("mask") == mask_link
              and composite.get("resize_source") is True
              and all(type(composite.get(k)) is int and composite[k] == 0 for k in ("x", "y")),
              "native repair must composite the generated region onto the exact source with the same red mask")
    else:
        kind, = control
        binding = bindings.get(kind, {})
        approved_map = fun.get("image")
        _need(binding.get("input") == "image" and approved_map == [binding.get("node"), 0]
              and _node(graph, approved_map, {"LoadImage"}) is not None,
              f"{kind} must connect its approved {kind} control map directly to the Fun patch")
    sampler, decode = _sampling_path(graph, out, repair=repair)
    _need(sampler.get("model") == [fun_id, 0] and decode.get("vae") == fun.get("vae"),
          "Fun ControlNet sampler and decode must use the patched model and same VAE")
    if z:
        _z_sampling(graph, sampler, decode, fun.get("model"), bindings)
        if repair:
            latent_id = sampler["latent_image"][0]
            _need(all(bindings.get(k) == {"node": latent_id, "input": k} for k in ("width", "height")),
                  "native Fun repair requires explicit width and height canvas bindings")
        return {"mask"} if repair else control
    positive, negative = sampler.get("positive"), sampler.get("negative")
    encoder = _node(graph, positive, {"TextEncodeQwenImage21"})
    _need(encoder is not None and isinstance(negative, list) and len(negative) == 2
          and negative[0] == positive[0] and type(negative[1]) is int and negative[1] == 1,
          "Qwen Fun conditioning must use the same Qwen image encoder outputs 0 and 1")
    _need(encoder.get("vae") == fun.get("vae"),
          "Qwen image encoder and Fun patch must share the same Qwen Image 2.1 VAE")
    clip = _node(graph, encoder.get("clip"), {"CLIPLoader"}) or {}
    _need(clip.get("type") == "qwen_image" and
          _safe_basename(clip.get("clip_name")) in _ENCODERS,
          "Qwen Image 2.1 requires a supported Qwen image encoder and qwen_image CLIPLoader type")
    _need(_node(graph, sampler.get("latent_image"), {"EmptyLatentImage"}) is not None,
          "Qwen Fun ControlNet requires an explicit EmptyLatentImage canvas")
    if repair:
        latent_id = sampler["latent_image"][0]
        _need(all(bindings.get(k) == {"node": latent_id, "input": k} for k in ("width", "height")),
              "native Fun repair requires explicit width and height canvas bindings")
        return {"mask"}
    return control


def validate_control_canvas(graph, assets, out=None):
    """Call after scalar bindings are applied; prevent unintended map resizing."""
    if not _typed(graph, _FUN) and not is_z_image_graph(graph):
        return
    if out is None:
        images = _typed(graph, "SaveImage")
        _need(len(images) == 1, "Still model requires exactly one SaveImage node")
        out = {"node": images[0][0]}
    repair = any("inpaint_image" in fields for _, fields in _typed(graph, _FUN))
    sampler, _ = _sampling_path(graph, out, repair=repair)
    canvas = _node(graph, sampler.get("latent_image"), {"EmptyLatentImage", "EmptySD3LatentImage"}) or {}
    width, height = canvas.get("width"), canvas.get("height")
    _need(all(type(side) is int and side > 0 and side % 16 == 0 for side in (width, height)),
          "Still canvas dimensions must be positive multiples of 16")
    if is_z_image_graph(graph):
        _need(width <= 2048 and height <= 2048, "Z-Image still canvas must not exceed 2048 per side")
        _need(type(canvas.get("batch_size")) is int, "Still route requires batch size 1")
    _need(canvas.get("batch_size") == 1, "Still route requires batch size 1")
    names = ("source", "mask") if repair else sorted(_KINDS & assets.keys())
    for name in names:
        asset = assets.get(name, {})
        _need((asset.get("width"), asset.get("height")) == (width, height),
              f"{name} control asset must match the output canvas exactly ({width}x{height})")


def validate_control_capabilities(caps, graph):
    """Reject old Z-Image-only node versions and missing exact patch choices."""
    patches = _typed(graph, _LOAD_PATCH)
    if not patches:
        return
    fun, loader = caps.get(_FUN, {}), caps.get(_LOAD_PATCH, {})
    _need(isinstance(fun, dict) and fun.get("python_module") == _MODULE,
          "ComfyUI lacks the built-in Apply Fun ControlNet node")
    description = re.sub(r"[-_\s]+", " ", str(fun.get("description", "")).lower())
    aliases = fun.get("search_aliases", ())
    z = is_z_image_graph(graph)
    family = "Z-Image-Turbo" if z else "Qwen Image 2.1"
    capability = "z image" if z else "qwen image 2.1"
    _need(capability in description
          or isinstance(aliases, (list, tuple)) and any(capability in re.sub(r"[-_\s]+", " ", str(alias).lower()) for alias in aliases),
          f"ComfyUI Apply Fun ControlNet does not advertise {family} support")
    _need(isinstance(loader, dict) and loader.get("python_module") == _MODULE,
          "ComfyUI lacks the built-in Load Model Patch node")
    if any("inpaint_image" in fields for _, fields in _typed(graph, _FUN)):
        fun_inputs = fun.get("input")
        optional = fun_inputs.get("optional") if isinstance(fun_inputs, dict) else None
        _need(isinstance(optional, dict) and all(
            isinstance(optional.get(name), (list, tuple)) and optional[name] and optional[name][0] == kind
            for name, kind in (("inpaint_image", "IMAGE"), ("mask", "MASK"))),
            "ComfyUI does not advertise native Fun inpainting ports")
    inputs = loader.get("input")
    required = inputs.get("required") if isinstance(inputs, dict) else None
    schema = required.get("name", ()) if isinstance(required, dict) else ()
    options = schema[0] if isinstance(schema, (list, tuple)) and schema else ()
    if options == "COMBO" and len(schema) > 1 and isinstance(schema[1], dict):
        options = schema[1].get("options", ())
    for _, patch in patches:
        filename = patch.get("name")
        _need(isinstance(options, (list, tuple)) and filename in options,
              f"Missing {family} Fun Union patch: {filename}; "
              "install it in ComfyUI/models/model_patches and refresh model listings")
