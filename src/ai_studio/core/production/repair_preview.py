"""Conservative resolution preview: prove dimensions drive the actual sampler."""
from __future__ import annotations

import math


def preview_canvas(prepared):
    """Return exact-ratio lower dimensions, or a reason not to offer a preview."""
    _, graph, bindings, assets, output = prepared
    if output["media_type"] != "image" or set(assets) & {"source", "mask", "pose", "depth", "canny"}:
        return None, "视频、修复遮罩及控制图需保留审核坐标，不建议缩小预览。"

    def upstream(link, classes):
        if isinstance(link, list) and len(link) == 2 and link[1] == 0:
            node = graph[link[0]]
            if node["class_type"] in classes:
                return link[0], node["inputs"]
        return None, {}

    save = graph[output["node"]]["inputs"]
    _, decode = upstream(save.get("images"), {"VAEDecode", "VAEDecodeTiled"})
    _, sampler = upstream(decode.get("samples"), {"KSampler", "KSamplerAdvanced"})
    node, canvas = upstream(sampler.get("latent_image"), {"EmptyLatentImage", "EmptySD3LatentImage"})
    if not node or any(bindings.get(k) != {"node": node, "input": k} for k in ("width", "height")):
        return None, "未证明宽高绑定控制保存画面的实际采样尺寸。"
    width, height = canvas["width"], canvas["height"]
    if canvas.get("batch_size") != 1 or min(width, height) < 320 or width % 16 or height % 16:
        return None, "没有符合相同比例和 16 像素对齐的低分辨率预览。"
    ratio_units = math.gcd(width // 16, height // 16)
    unit_w, unit_h = width // ratio_units, height // ratio_units
    scale_units = max(ratio_units // 2, math.ceil(256 / min(unit_w, unit_h)))
    if scale_units / ratio_units > 0.8:
        return None, "保留比例且不低于短边 256 像素时，没有足够低成本的画幅。"
    return {"width": unit_w * scale_units, "height": unit_h * scale_units}, None
