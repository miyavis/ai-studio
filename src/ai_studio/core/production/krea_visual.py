"""Explicit Krea 2 Turbo artwork route; no unverified reference or control ports."""
from .control_compat import _need, _node, _safe_basename, _sampling_path, _typed

_MODEL = "krea2_turbo_fp8_scaled.safetensors"
_ENCODER = "qwen3vl_4b_fp8_scaled.safetensors"
_VAE = "qwen_image_vae.safetensors"


def is_krea_graph(graph):
    return any(_safe_basename(fields.get("unet_name")) == _MODEL
               for _, fields in _typed(graph, "UNETLoader")) or any(
                   fields.get("type") == "krea2" for _, fields in _typed(graph, "CLIPLoader"))


def validate_krea_graph(graph, out, binds, assets):
    if not is_krea_graph(graph):
        return
    _need(out.get("media_type") == "image" and not assets,
          "Krea 2 Turbo art route only supports plain stills; references, control maps and repair cannot be dropped")
    sampler, decode = _sampling_path(graph, out)
    _need(len(_typed(graph, "KSampler")) == 1, "Krea 2 requires one KSampler")
    base = _node(graph, sampler.get("model"), {"UNETLoader"}) or {}
    vae = _node(graph, decode.get("vae"), {"VAELoader"}) or {}
    _need(_safe_basename(base.get("unet_name")) == _MODEL
          and _safe_basename(vae.get("vae_name")) == _VAE, "Krea 2 Turbo requires its FP8 model and Qwen Image VAE")
    pos, neg = sampler.get("positive"), sampler.get("negative")
    enc = _node(graph, pos, {"CLIPTextEncode"}) or {}
    negative = _node(graph, neg, {"CLIPTextEncode"}) or {}
    clip = _node(graph, enc.get("clip"), {"CLIPLoader"}) or {}
    _need(clip.get("type") == "krea2" and _safe_basename(clip.get("clip_name")) == _ENCODER
          and pos != neg and negative.get("clip") == enc.get("clip") and negative.get("text") == "",
          "Krea 2 requires its Qwen3-VL encoder, actual positive text and separate empty negative")
    _need(binds.get("prompt") == {"node": pos[0], "input": "text"} and "negative_prompt" not in binds,
          "Krea 2 CFG 1 requires positive prompt binding and no negative prompt binding")
    _need(type(sampler.get("steps")) is int and sampler["steps"] == 8 and sampler.get("cfg") == 1
          and sampler.get("denoise") == 1 and sampler.get("sampler_name") == "euler"
          and sampler.get("scheduler") == "simple", "Krea 2 Turbo uses 8 steps, CFG 1 and euler/simple")
    canvas = _node(graph, sampler.get("latent_image"), {"EmptyLatentImage"}) or {}
    _need(type(canvas.get("batch_size")) is int and canvas["batch_size"] == 1
          and all(type(side) is int and 16 <= side <= 2048 and side % 16 == 0
                  for side in (canvas.get("width"), canvas.get("height"))),
          "Krea 2 canvas must be one still with positive multiples of 16 up to 2048")
