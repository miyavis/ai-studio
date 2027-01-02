"""Opt-in, ordered Qwen still references and source-preserving masked composites."""
from __future__ import annotations

import io

# Share the reviewed model names and direct-link validation with Fun ControlNet.
from .control_compat import _BASES, _ENCODERS, _VAES, _node, _safe_basename


def ordered_requests(settings, cast, scene_id, *, continuity=False):
    """Return (kind, id, selectors, role) in shot-approved image-slot order."""
    slots = settings["reference_slots"]
    if "characters" in settings or "scene" in settings:
        raise ValueError("reference_slots cannot be mixed with implicit character/scene selectors")
    if isinstance(slots, list) and not slots and "repair" in settings:
        return []  # Explicit source-only repair without losing narrative cast metadata.
    if continuity and not slots:
        raise ValueError("continuity requires at least one active approved reference")
    if not isinstance(slots, list) or not (1 if continuity else 2) <= len(slots) <= 16:
        raise ValueError("reference_slots needs 2–16 approved inputs (or [] for source-only repair)")
    found = []
    for slot in slots:
        if not isinstance(slot, dict):
            raise ValueError("reference_slots entries must be objects")
        role, asset_id = slot.get("role"), slot.get("asset_id")
        if role not in ("identity", "wardrobe", "scene") or not isinstance(asset_id, str) or not asset_id.strip():
            raise ValueError("each reference slot requires role identity/wardrobe/scene and asset_id")
        kind = "scene" if role == "scene" else "character"
        if not (asset_id == scene_id if kind == "scene" else asset_id in cast):
            raise ValueError(f"reference slot {asset_id} does not belong to the shot")
        found.append((kind, asset_id, {k:v for k,v in slot.items() if k not in ("role","asset_id")}, role))
    if ({s[1] for s in found if s[0] == "character"} != set(cast)
            or bool(scene_id) != any(s[0] == "scene" for s in found)):
        raise ValueError("reference_slots must explicitly cover each cast member and scene_id")
    return found


def _require(ok, msg):
    if not ok:
        raise ValueError(msg)


def is_qwen_repair(graph, assets):
    return ("source" in assets and "mask" in assets
            and any(n["class_type"] == "TextEncodeQwenImage21" for n in graph.values()))


def _check_model_path(graph, encoder, sampler, decoder):
    # A compatible node class or an unused model loader is not enough. Check
    # the model actually sampled and the VAE actually feeding the output.
    model_link = sampler.get("model")
    fun = _node(graph, model_link, {"ZImageFunControlnet"})
    if fun is not None:
        # routing validates the exact published patch, controls and wiring in
        # validate_control_graph; verify the same base path here too.
        model_link = fun.get("model")
        _require(fun.get("vae") == encoder.get("vae"),
                 "Qwen Fun patch must use the encoder VAE")
    base = _node(graph, model_link, {"UNETLoader"}) or {}
    _require(_safe_basename(base.get("unet_name")) in _BASES,
             "Qwen Image 2.1 base diffusion model required for sampler")
    clip = _node(graph, encoder.get("clip"), {"CLIPLoader"}) or {}
    _require(clip.get("type") == "qwen_image" and _safe_basename(clip.get("clip_name")) in _ENCODERS,
             "Qwen Image 2.1 encoder requires a supported Qwen encoder and qwen_image CLIPLoader type")
    vae = _node(graph, encoder.get("vae"), {"VAELoader"}) or {}
    _require(_safe_basename(vae.get("vae_name")) in _VAES and decoder.get("vae") == encoder.get("vae"),
             "Qwen Image 2.1 encoder and output decoder must share the supported Qwen VAE")


def configure(graph, binds, assets, out, *, continuity=False, require_all_refs=False, pruna=False):
    """Bind reference roles to the actual positive encoder, not just any reachable loader."""
    refs = [r for key,r in assets.items() if "reference_role" in r
            or (require_all_refs and key.startswith("ref_"))]
    repair = is_qwen_repair(graph, assets)
    if not refs and not repair:
        return
    _require(out["media_type"] == "image", "Qwen reference/repair route must output a still")
    _require(not (refs and repair), "select a reference shot or a source-only repair shot")
    encoders = [(k,n["inputs"]) for k,n in graph.items() if n["class_type"] == "TextEncodeQwenImage21"]
    _require(len(encoders) == 1, "exactly one Qwen image encoder required")
    enc_id, enc = encoders[0]
    _require(binds.get("prompt") == {"node":enc_id, "input":"prompt"}, "bind the shot prompt to the Qwen encoder")
    sink = graph[out["node"]]["inputs"].get("images")
    def upstream(link, cls):
        _require(isinstance(link,list) and len(link) == 2 and link[1] == 0 and
                 graph[link[0]]["class_type"] == cls, f"expected direct {cls} output")
        return graph[link[0]]["inputs"]
    if repair:
        src_id, mask_id = binds["source"]["node"], binds["mask"]["node"]
        expected = {"image_1": [src_id, 0]}
        composite = upstream(sink, "ImageCompositeMasked")
        _require(composite.get("destination") == [src_id,0] and composite.get("mask") == [mask_id,0]
                 and composite.get("resize_source") is True and
                 all(type(composite.get(k)) is int and composite[k] == 0 for k in ("x","y")),
                 "masked repair requires the original destination, red mask and zero-offset resize")
        sink = composite.get("source")
    else:
        expected = {f"image_{i}":[binds[f"ref_{i}"]["node"],0] for i in range(1, len(refs)+1)}
        roles = []
        for i in range(1, len(refs)+1):
            ref = assets[f"ref_{i}"]
            meta = ", ".join(f"{k}={ref[k]}" for k in ("view","outfit","expression","version") if k in ref)
            role = ref.get("reference_role")
            if role is None and require_all_refs:
                role = {"character_identity":"identity", "scene_reference":"scene"}.get(ref.get("role"))
            _require(isinstance(role,str) and bool(role), "approved asset reference role is not proven")
            use = f"Image {i}: {role} for {ref['asset_id']}" + (f" ({meta})" if meta else "")
            if continuity:
                scope = {"identity": "character identity only, not outfit, pose or framing",
                         "wardrobe": "clothing and accessories only, not framing, face or pose",
                         "scene": "location design and set details only, not viewpoint or framing"}
                use += "; use for " + scope[role]
            roles.append(use)
        enc["prompt"] = "Reference roles (in input order):\n" + "\n".join(roles) + "\nShot: " + enc["prompt"]
    _require(enc["images"] == expected, "Qwen image indices must match approved bindings in order")
    decoder = upstream(sink, "VAEDecode")
    sampler = upstream(decoder.get("samples"), "SamplerCustom" if pruna else "KSampler")
    if pruna:
        lora = upstream(sampler.get("model"), "LoraLoaderModelOnly")
        sampler = {**sampler, "model": lora.get("model")}
    _require(sampler.get("positive") == [enc_id,0] and sampler.get("negative") == [enc_id,1],
             "Qwen references must condition the candidate sampler")
    _check_model_path(graph, enc, sampler, decoder)
    if repair and "width" not in binds and "height" not in binds:
        latent = upstream(sampler.get("latent_image"), "EmptyLatentImage")
        width,height = (assets["source"][k] for k in ("width","height"))
        scale = min(1.,1024 / max(width,height))
        latent.update(width=max(64,round(width*scale/16)*16), height=max(64,round(height*scale/16)*16))


def _unambiguous(image, label):
    # LoadImage discards transparency and applies EXIF orientation; neither may
    # silently change the approved source/coordinate system.
    _require(image.getexif().get(274,1) == 1, f"normalize {label} EXIF orientation before repair")
    _require(image.mode in ("1","L","LA","P","RGB","RGBA"), f"convert {label} to 8-bit RGB/grayscale first")
    if "A" in image.getbands() or "transparency" in image.info:
        _require(image.convert("RGBA").getchannel("A").getextrema() == (255,255),
                 f"flatten transparent {label} explicitly before repair")


def _check_mask_image(image):
    _unambiguous(image, "mask")
    _require(image.format == "PNG" and image.mode in ("1", "L")
             and not getattr(image, "is_animated", False),
             "repair mask must be a single-channel static grayscale PNG")
    minimum, maximum = image.getextrema()
    _require(minimum == 0 and maximum > 0,
             "repair mask must contain both black protected and non-black editable pixels")


def check_repair_input(data, label):
    from PIL import Image

    with Image.open(io.BytesIO(data)) as image:
        _unambiguous(image, label)
        if label == "mask":
            _check_mask_image(image)
        return image.size


def verify_repair_pixels(data, source, mask):
    """Black pixels must remain RGB-identical in the final source-sized PNG."""
    from PIL import Image, ImageChops

    candidate = io.BytesIO(data) if isinstance(data, bytes) else data
    with Image.open(candidate) as result, Image.open(source) as original, Image.open(mask) as stencil:
        _unambiguous(result,"candidate")
        _unambiguous(original,"source")
        _check_mask_image(stencil)
        _require(result.format == "PNG", "masked repair output must be lossless PNG")
        _require(result.size == original.size == stencil.size, "masked repair changed original dimensions")
        black = stencil.convert("L").point(lambda p: 255 if p == 0 else 0)
        diff = ImageChops.difference(original.convert("RGB"),result.convert("RGB"))
        _require(not Image.composite(diff,Image.new("RGB",diff.size),black).getbbox(),
                 "masked repair changed pixels outside the edit area")
