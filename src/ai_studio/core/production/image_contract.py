"""Expected still-image output from the *compiled* pixel path, not project defaults.

Unknown shapes are advisory for legacy graphs. Never use a conditioning/reference
branch, an unrelated latent, or a declared delivery resolution as a substitute.
"""
from __future__ import annotations

def display_size(image):
    """Comfy's LoadImage and our QC/finish interpret EXIF orientation."""
    return image.size[::-1] if image.getexif().get(274, 1) in (5, 6, 7, 8) else image.size


def _shape(fields):
    dims = fields.get("width"), fields.get("height")
    return dims if all(type(v) is int and v > 0 for v in dims) else None


def expected_canvas(graph, out, binds, asset_sizes):
    """Return (width, height) iff the reviewed output dimensions can be inferred."""
    if out.get("media_type") != "image":
        return None
    if "source" in asset_sizes and "mask" in asset_sizes:
        return asset_sizes["source"]  # final repair composite, not the sampled patch
    loaders = {binds[label]["node"]: size for label, size in asset_sizes.items()}
    link = graph[out["node"]]["inputs"].get("images")
    # Only the typed, size-preserving signal port is transparent. In particular
    # an unknown VAE encode/crop/scale must not inherit some reachable latent.
    ports = {"ImageInvert":"image", "ImageFromBatch":"image", "ImageBlend":"image1",
             "ImageCompositeMasked":"destination", "VAEDecode":"samples", "VAEDecodeTiled":"samples",
             "KSampler":"latent_image","KSamplerAdvanced":"latent_image","SamplerCustom":"latent_image",
             "RepeatLatentBatch":"samples","SetLatentNoiseMask":"samples","LatentCompositeMasked":"destination"}
    seen = set()
    while isinstance(link, list) and len(link) == 2 and link[1] == 0:
        nid = link[0]
        if nid in seen or nid not in graph:
            return None
        seen.add(nid)
        node = graph[nid]
        cls, fields = node["class_type"], node["inputs"]
        if cls == "LoadImage":
            return loaders.get(nid)
        if cls == "ImageScale":
            return _shape(fields)  # one axis may be automatic: not proven here
        if cls in ("EmptyLatentImage", "EmptySD3LatentImage"):
            return _shape(fields)
        link = fields.get(ports[cls]) if cls in ports else None
    return None


def require_canvas(actual, expected):
    if expected is not None and tuple(actual) != tuple(expected):
        raise ValueError(f"image dimensions {actual[0]}×{actual[1]} differ from approved "
                         f"canvas {expected[0]}×{expected[1]}")
