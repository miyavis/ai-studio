"""Exact dispatch identity across ComfyUI's history FLOAT coercion.

ComfyUI validation changes integer literals in typed FLOAT sockets to Python
floats before queueing. The historical receipt retains the pre-validation
SHA, so reverse only this known conversion and require its exact SHA preimage.
"""
from __future__ import annotations

from copy import deepcopy
from hashlib import sha256
from itertools import combinations
import math

from ai_studio.core.asset_tasks.ledger import storage

# Verified FLOAT sockets from native ComfyUI schemas (nodes.py,
# comfy_extras/nodes_{model_advanced,ace,audio,minimax_music,video}.py)
# and the pinned MiniMax H3 Director nodes/director{,_common}.py.
# Unknown/custom sockets, links, INT seeds/dimensions and bools are never coerced.
_FLOAT_INPUTS = {
    "KSampler": ("cfg", "denoise"),
    "KSamplerAdvanced": ("cfg",),
    "ModelSamplingAuraFlow": ("shift",),
    "ModelSamplingSD3": ("shift",),
    "LoraLoaderModelOnly": ("strength_model",),
    "CreateVideo": ("fps",),
    "MiniMaxH3Director": ("cfg", "frame_rate", "shift_audio", "shift_video"),
    "TextEncodeAceStepAudio1.5": ("duration", "cfg_scale", "temperature", "top_p", "min_p"),
    "TextEncodeAceMusicFlash": ("duration",),
    "MiniMaxMusic3TextEncode": ("max_duration", "cfg_scale"),
    "EmptyAceStep1.5LatentAudio": ("seconds",),
    "EmptyAceMusicFlashLatentAudio": ("seconds",),
    "EmptyMiniMaxMusic3LatentAudio": ("seconds",),
    "EmptyLatentAudio": ("seconds",),
}
_MAX_FIELDS = 10
_MAX_HASH_BYTES = 16 << 20


def graph_matches(graph, expected_sha256, *, encode=storage.encoded):
    """No loose equality or rewritten receipts; bound speculative hashing."""
    if not isinstance(graph, dict):
        return False
    try:
        raw = encode(graph)
        if sha256(raw).hexdigest() == expected_sha256:
            return True
        fields = []
        for node, spec in graph.items():
            if not isinstance(spec, dict) or not isinstance(spec.get("class_type"), str):
                return False
            inputs = spec.get("inputs")
            if not isinstance(inputs, dict):
                return False
            for name in _FLOAT_INPUTS.get(spec["class_type"], ()):
                value = inputs.get(name)
                if (type(value) is float and math.isfinite(value) and value.is_integer()
                        and abs(value) <= 2**53 and not (value == 0 and math.copysign(1, value) < 0)):
                    fields.append((node, name, value))
        if not fields or len(fields) > _MAX_FIELDS or len(raw) * (2**len(fields)-1) > _MAX_HASH_BYTES:
            return False
        candidate = deepcopy(graph)
        # Try the common full-coercion case first, then subsets; all other
        # JSON bytes (including source labels and IDs) remain SHA-bound.
        for count in range(len(fields), 0, -1):
            for changed in combinations(fields, count):
                for node, name, value in changed:
                    candidate[node]["inputs"][name] = int(value)
                if sha256(encode(candidate)).hexdigest() == expected_sha256:
                    return True
                for node, name, value in changed:
                    candidate[node]["inputs"][name] = value
        return False
    except (TypeError, ValueError, OverflowError, RecursionError):
        return False
