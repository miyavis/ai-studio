"""Native ComfyUI routes distilled from official template topologies.

No demo prompts/lyrics, downloads, reference-track inputs, or custom code nodes.
Graph validation uses actual live node schemas, not a ComfyUI version guess.
"""
from __future__ import annotations

import math

from .config import ROUTES, need

OUTPUT = "90"
OUTPUT_CLASS = "SaveAudioAdvanced"
OUTPUT_KEY = "audio"
LEGACY_OUTPUT_CLASS = "SaveAudio"


def _node(class_name, **inputs):
    return {"class_type": class_name, "inputs": inputs}


def _link(node, port=0):
    return [str(node), port]


def _weight(route, i):
    return route.weights[i].split("/")[-1]


def _sampler(model, positive, negative, latent, seed, steps, cfg, sampler="euler"):
    return _node("KSampler", seed=seed, steps=steps, cfg=cfg, sampler_name=sampler, scheduler="simple",
                 denoise=1, model=_link(model), positive=_link(positive),
                 negative=_link(negative), latent_image=_link(latent))


def _ace_step(route_id, route, p, seed):
    graph = {}
    if route_id == "ace-step-turbo":
        graph["1"] = _node("CheckpointLoaderSimple", ckpt_name=_weight(route, 0))
        clip, vae = _link(1, 1), _link(1, 2)
    else:
        graph["1"] = _node("UNETLoader", unet_name=_weight(route, 0), weight_dtype="default")
        graph["2"] = _node("DualCLIPLoader", clip_name1=_weight(route, 1), clip_name2=_weight(route, 2),
                           type="ace", device="default")
        graph["3"] = _node("VAELoader", vae_name=_weight(route, 3))
        clip, vae = _link(2), _link(3)
    model = _link(1)
    if p.get("lora"):
        graph["10"] = _node("LoraLoaderModelOnly", model=model,
                            lora_name=p["lora"]["name"], strength_model=p["lora"]["strength"])
        model = _link(10)
    graph["4"] = _node("ModelSamplingAuraFlow", model=model, shift=3)
    graph["5"] = _node("TextEncodeAceStepAudio1.5", clip=clip, tags=p["tags"],
                       lyrics=p["lyrics"] or "[Instrumental]", seed=seed, bpm=p["bpm"] or 120,
                       duration=p["duration"], timesignature=p["timesignature"], language=p["language"],
                       keyscale=p["keyscale"] or "C major", generate_audio_codes=True,
                       cfg_scale=2, temperature=0.85, top_p=1 if route_id.endswith("sft") else 0.9, top_k=0, min_p=0)
    graph["6"] = _node("ConditioningZeroOut", conditioning=_link(5))
    graph["7"] = _node("EmptyAceStep1.5LatentAudio", seconds=p["duration"], batch_size=1)
    step, cfg = (50, 7) if route_id.endswith("sft") else (8, 1)
    graph["8"] = _sampler(4, 5, 6, 7, seed, step, cfg)
    graph["9"] = _node("VAEDecodeAudio", samples=_link(8), vae=vae)
    return graph


def _caption(p):
    info = [p["tags"], p["keyscale"], f'{p["bpm"]} BPM' if p["bpm"] else "", f'{p["timesignature"]}/4']
    if p["mode"] == "instrumental":
        info.append("instrumental")
    if p["language"] != "unknown":
        info.append("vocal language: " + p["language"])
    return ", ".join(t for t in info if t)


def _ace_flash(route, p, seed):
    # Official template's single-encoder mode generates its own plan and ABC;
    # seconds from the encoder is the realized audio-token length.
    return {
        "1": _node("CheckpointLoaderSimple", ckpt_name=_weight(route, 0)),
        "5": _node("TextEncodeAceMusicFlash", clip=_link(1, 1), caption=_caption(p), lyrics=p["lyrics"],
                   duration=p["duration"], seed=seed, use_abc=True, plan_mode="generate"),
        "6": _node("ConditioningZeroOut", conditioning=_link(5)),
        "7": _node("EmptyAceMusicFlashLatentAudio", seconds=_link(5, 1), batch_size=1),
        "8": _sampler(1, 5, 6, 7, seed, 15, 1, "ab3"),
        "9": _node("VAEDecodeAudio", samples=_link(8), vae=_link(1, 2)),
    }


def _minimax(route, p, seed):
    return {
        "1": _node("UNETLoader", unet_name=_weight(route, 0), weight_dtype="default"),
        "2": _node("CLIPLoader", clip_name=_weight(route, 1), type="minimax", device="default"),
        "3": _node("VAELoader", vae_name=_weight(route, 2)),
        "5": _node("MiniMaxMusic3TextEncode", clip=_link(2), caption=_caption(p), lyrics=p["lyrics"],
                   seed=seed, max_duration=p["duration"], cfg_scale=1.7, top_k=50),
        "6": _node("ConditioningZeroOut", conditioning=_link(5)),
        "7": _node("EmptyMiniMaxMusic3LatentAudio", seconds=_link(5, 1), batch_size=1),
        "8": _sampler(1, 5, 6, 7, seed, 30, 1.7),
        "9": _node("VAEDecodeAudioTiled", samples=_link(8), vae=_link(3), tile_size=1536, overlap=64),
    }


def _stable(route, p, seed):
    return {
        "1": _node("CheckpointLoaderSimple", ckpt_name=_weight(route, 0)),
        "2": _node("CLIPLoader", clip_name=_weight(route, 1), type="stable_audio", device="default"),
        "5": _node("CLIPTextEncode", clip=_link(2), text=_caption(p) if p["mode"] != "sfx" else p["tags"]),
        "6": _node("CLIPTextEncode", clip=_link(2), text=""),
        "7": _node("EmptyLatentAudio", seconds=p["duration"], batch_size=1),
        "8": _sampler(1, 5, 6, 7, seed, 8, 1, "lcm"),
        "9": _node("VAEDecodeAudio", samples=_link(8), vae=_link(1, 2)),
    }


def compile_graph(p, seed, prefix):
    route_id = p["route_id"]
    route = ROUTES[route_id]
    if route.family == "ace-step":
        graph = _ace_step(route_id, route, p, seed)
    else:
        graph = {"ace-music": _ace_flash, "minimax": _minimax, "stable-audio": _stable}[route.family](route, p, seed)
    graph[OUTPUT] = _node(OUTPUT_CLASS, audio=_link(9), filename_prefix=prefix, format="flac")
    return graph


def _fields(info, inputs, cls):
    groups = info.get("input")
    need(isinstance(groups, dict), f"{cls} 的服务器输入定义无效")
    fields, required = {}, set()

    def expand(groups, prefix=""):
        for group in ("required", "optional"):
            collection = groups.get(group, {})
            need(isinstance(collection, dict), f"{cls} 的服务器输入组无效")
            for key, schema in collection.items():
                path = prefix + key
                need(path not in fields and isinstance(schema, (list, tuple)) and schema,
                     f"{cls}.{path} 的服务器定义无效")
                kind = schema[0]
                if kind == "COMFY_DYNAMICCOMBO_V3":
                    options = schema[1].get("options") if len(schema) > 1 and isinstance(schema[1], dict) else None
                    need(isinstance(options, list) and all(isinstance(opt, dict) for opt in options) and not prefix,
                         f"{cls}.{path} 的动态选项无效")
                    branches = {opt.get("key"): opt.get("inputs", {}) for opt in options}
                    fields[path] = [list(branches)]
                    if path in inputs:
                        value = inputs[path]
                        need(isinstance(value, str) and value in branches and isinstance(branches[value], dict),
                             f"{cls}.{path} 不支持 {value!r}")
                        expand(branches[value], path + ".")
                else:
                    fields[path] = schema
                if group == "required":
                    required.add(path)

    expand(groups)
    need(required <= set(inputs) <= set(fields),
         f"{cls} 输入签名不兼容（缺少 {sorted(required-set(inputs))}；不识别 {sorted(set(inputs)-set(fields))}）")
    return fields


def adapt_output(graph, capabilities):
    """Same native FLAC output on older servers; never substitute a model."""
    if isinstance(capabilities, dict) and OUTPUT_CLASS not in capabilities and LEGACY_OUTPUT_CLASS in capabilities:
        sink = graph[OUTPUT]["inputs"]
        graph[OUTPUT] = _node(LEGACY_OUTPUT_CLASS, audio=sink["audio"], filename_prefix=sink["filename_prefix"])
    return graph


def validate_live(graph, capabilities):
    """Prove every literal and cable, incl. weight combo membership and output."""
    need(isinstance(capabilities, dict) and capabilities, "ComfyUI /object_info 返回无效节点表")
    for node in graph.values():
        cls, inputs = node["class_type"], node["inputs"]
        info = capabilities.get(cls)
        need(isinstance(info, dict), f"缺少 ComfyUI 原生节点 {cls}")
        if cls in (OUTPUT_CLASS, LEGACY_OUTPUT_CLASS):
            need(info.get("output_node") is True, f"{cls} 不是服务器声明的输出节点")
        fields = _fields(info, inputs, cls)
        for key, value in inputs.items():
            schema = fields[key]
            kind, params = schema[0], schema[1] if len(schema) > 1 and isinstance(schema[1], dict) else {}
            label = f"{cls}.{key}"
            if isinstance(value, list):
                parent, slot = value
                parent_info = capabilities.get(graph[parent]["class_type"])
                output_types = parent_info.get("output") if isinstance(parent_info, dict) else None
                need(isinstance(kind, str) and isinstance(output_types, (list, tuple))
                     and slot < len(output_types) and output_types[slot] in kind.split(","),
                     f"{label} 的输入连线未通过服务器类型校验")
                continue
            choices = kind if isinstance(kind, (list, tuple)) else params.get("options") if kind == "COMBO" else None
            if key == "lora_name":
                need(isinstance(choices, (list, tuple)) and all(isinstance(x, str) for x in choices),
                     "服务器未公开可选择的实际 LoRA 权重选项")
            if choices is not None:
                need(isinstance(choices, (list, tuple)) and value in choices,
                     f"{label} 缺少已安装权重或兼容选项 {value!r}")
                continue
            acceptable = (isinstance(value, str) if kind == "STRING" else type(value) is bool if kind == "BOOLEAN"
                          else type(value) is int if kind == "INT"
                          else type(value) in (int, float) and math.isfinite(value) if kind == "FLOAT" else False)
            need(acceptable, f"{label} 的值类型未通过服务器校验")
            if kind in ("INT", "FLOAT"):
                need(params.get("min", -math.inf) <= value <= params.get("max", math.inf),
                     f"{label} 超出服务器允许范围")
