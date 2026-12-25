"""Native ComfyUI SeedVR2 graph assembled from documented core node contracts.

Official references:
https://github.com/Comfy-Org/ComfyUI/pull/14424
https://github.com/Comfy-Org/ComfyUI/blob/master/comfy_extras/nodes_seedvr.py
https://github.com/Comfy-Org/docs/blob/main/tutorials/utility/seedvr2.mdx
"""
from __future__ import annotations

from copy import deepcopy

from ai_studio.core.production.routing import _live_checks

MODEL = "seedvr2_3b_int8_convrot.safetensors"
VAE = "seedvr2_ema_vae_fp16.safetensors"
VERSION = "native-seedvr2-3b-int8-manual-v1"
CHUNK_FRAMES = 13
CHUNK_OVERLAP = 1
DYNAMIC = "COMFY_DYNAMICCOMBO_V3"
SINK = "14"


def native_graph(plan):
    def node(cls, **fields):
        return {"class_type": cls, "inputs": fields}
    width, height = plan["size"]
    ident = plan["plan_id"]
    return {
        "1": node("LoadVideo", file=f"studio_seedvr2_{ident}.mp4"),
        "2": node("GetVideoComponents", video=["1", 0]),
        "3": node("ImageScale", image=["2", 0], upscale_method="lanczos",
                  width=width, height=height, crop="disabled"),
        "4": node("SeedVR2Preprocess", resized_images=["3", 0]),
        "5": node("VAELoader", vae_name=VAE),
        "6": node("UNETLoader", unet_name=MODEL, weight_dtype="default"),
        "7": node("VAEEncodeTiled", pixels=["4", 0], vae=["5", 0], tile_size=256,
                  overlap=64, temporal_size=16, temporal_overlap=4),
        "8": node("SeedVR2TemporalChunk", latent=["7", 0], temporal_overlap=CHUNK_OVERLAP,
                  chunking_mode="manual", **{"chunking_mode.frames_per_chunk": CHUNK_FRAMES}),
        "9": node("SeedVR2Conditioning", model=["6", 0], vae_conditioning=["8", 0]),
        "10": node("KSampler", model=["6", 0], positive=["9", 0], negative=["9", 1],
                   latent_image=["8", 0], seed=plan["seed"], steps=1, cfg=1.0,
                   sampler_name="euler", scheduler="simple", denoise=1.0),
        "11": node("SeedVR2TemporalMerge", latents=["10", 0], temporal_overlap=["8", 1]),
        "12": node("VAEDecodeTiled", vae=["5", 0], samples=["11", 0], tile_size=256,
                   overlap=64, temporal_size=16, temporal_overlap=4),
        "13": node("SeedVR2PostProcessing", images=["12", 0], original_resized_images=["3", 0],
                   color_correction_method="lab"),
        "15": node("CreateVideo", images=["13", 0], fps=["2", 2], bit_depth=8, color_space="sRGB",
                   codec="none"),
        SINK: node("SaveVideo", video=["15", 0], filename_prefix="studio_seedvr2_" + ident,
                   format="mp4", **{"format.codec": "h264", "format.codec.encoding": "re-encode",
                                    "format.codec.encoding.crf": 14.0}),
    }


def check_capabilities(graph, capabilities, *, input_staged=False):
    """Validate native manual chunk selector and every real node/weight/port.

    In read-only preflight the planned input is not yet installed; only that
    combo's current filename choices are exempt. After staging recheck exact name.
    """
    caps = deepcopy(capabilities)
    def need(ok, text):
        if not ok:
            raise ValueError(text)
    try:
        split = caps["SeedVR2TemporalChunk"]
        merge = caps["SeedVR2TemporalMerge"]
        need(split.get("output_is_list") == [True, False] and merge.get("is_input_list") is True,
             "SeedVR2 时域分块/合并缺少原生列表端口")
        inputs = split["input"]
        required, optional = inputs["required"], inputs.get("optional", {})
        schema = required["chunking_mode"]
        need(schema[0] == DYNAMIC, "本机缺少 native SeedVR2 manual chunking V3")
        options = schema[1]["options"]
        choices = {o["key"]: o["inputs"] for o in options}
        manual = choices["manual"]
        req, opt = manual.get("required", {}), manual.get("optional", {})
        need(set(req) | set(opt) == {"frames_per_chunk"}, "SeedVR2 手动分块输入与官方契约不兼容")
        required["chunking_mode"] = [list(choices)]
        for source, destination in ((req, required), (opt, optional)):
            if "frames_per_chunk" in source:
                destination["chunking_mode.frames_per_chunk"] = source["frames_per_chunk"]
        inputs["optional"] = optional
        load = caps["LoadVideo"]["input"]["required"]["file"]
        planned = graph["1"]["inputs"]["file"]
        if isinstance(load[0], (list, tuple)) and all(isinstance(v, str) for v in load[0]):
            if not input_staged:
                caps["LoadVideo"]["input"]["required"]["file"] = [list(load[0]) + [planned], *load[1:]]
        elif (load[0] == "COMBO" and isinstance(load[1].get("options"), (list, tuple))
              and all(isinstance(v, str) for v in load[1]["options"])):
            if not input_staged:
                load[1]["options"] = list(load[1]["options"]) + [planned]
        else:
            need(False, "LoadVideo 缺少实际本地文件选择器")
        need(caps["SaveVideo"]["input"]["required"]["format"][0] == DYNAMIC,
             "SeedVR2 路线需要 native SaveVideo V3 格式/编码选项")
        need(all(caps[n["class_type"]].get("output_node") is not True for key, n in graph.items() if key != SINK),
             "超分图含额外输出节点")
    except (KeyError, TypeError, IndexError) as exc:
        raise ValueError("本机缺少所需 native SeedVR2 节点或动态字段") from exc
    _live_checks(caps, graph)
    return {"status": "preflight_pass", "required_nodes": sorted({n["class_type"] for n in graph.values()}),
            "input_verified": input_staged, "weights": {"diffusion": MODEL, "vae": VAE},
            "manual_chunk_pixel_frames": CHUNK_FRAMES, "latent_overlap": CHUNK_OVERLAP}
