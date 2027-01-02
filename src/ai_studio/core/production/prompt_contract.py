"""Apply authored still text only to conditioning paths whose effect is known."""

import math


_SAMPLERS = {"KSampler", "KSamplerAdvanced", "SamplerCustom"}
_ENCODERS = {
    "CLIPTextEncode": {"positive": ("text", 0), "negative": ("text", 0)},
    "TextEncodeQwenImage21": {"positive": ("prompt", 0), "negative": ("negative_prompt", 1)},
}


def _binding_link(graph, bindings, label, polarity):
    binding = bindings.get(label)
    if binding is None:
        raise ValueError(f"authored still text requires a {label} binding")
    node_id, field = binding["node"], binding["input"]
    node = graph[node_id]
    spec = _ENCODERS.get(node["class_type"], {}).get(polarity)
    if not spec or field != spec[0] or not isinstance(node["inputs"][field], str):
        raise ValueError(f"{label} must bind a supported still {polarity} text encoder")
    return [node_id, spec[1]]


def _direct_conditioning(graph, link, polarity):
    if not isinstance(link, list) or len(link) != 2:
        return False
    node_id, slot = link
    node = graph[node_id]
    spec = _ENCODERS.get(node["class_type"], {}).get(polarity)
    return bool(spec and slot == spec[1] and isinstance(node["inputs"].get(spec[0]), str))


def _cfg_uses_negative(sampler):
    cfg = sampler.get("cfg")
    return (type(cfg) is int or (type(cfg) is float and math.isfinite(cfg))) and cfg > 1


def apply_still_prompts(graph, bindings, project, shot, settings, *, turbo):
    """Apply locked project style after the shot prompt, before director suffixes.

    Caller has checked graph links and filled the base scalar bindings. An
    unset negative keeps the graph default; an authored empty string clears it
    on CFG-enabled routes. CFG-1 Turbo accepts only an unset or empty negative.
    """
    style = project.get("style_suffix")
    if style is not None and not isinstance(style, str):
        raise ValueError("style_suffix must be text")
    style = (style or "").strip()
    if "drama" in settings and project.get("production", {}).get("kind") in ("comic", "mv"):
        from ai_studio.core.director.drama import direction
        style = " ".join(filter(None, (style, direction(shot))))

    negative = None
    for authored in (settings, shot, project):
        if "negative_prompt" in authored:
            negative = authored["negative_prompt"]
            if not isinstance(negative, str):
                raise ValueError("negative_prompt must be text")
            negative = negative.strip()
            break
    if turbo:
        if negative:
            raise ValueError("Turbo CFG 1 ignores negative prompts; remove them and express requirements positively")
        negative = None
    if not style and negative is None:
        return  # Keep the exact compiled graph and route ID for existing intent.

    samplers = [node["inputs"] for node in graph.values() if node["class_type"] in _SAMPLERS]
    positive_link = _binding_link(graph, bindings, "prompt", "positive")
    if not samplers or any(s.get("positive") != positive_link for s in samplers):
        raise ValueError("style_suffix/negative_prompt require the authored positive branch to drive still sampling")

    if negative is not None:
        negative_link = _binding_link(graph, bindings, "negative_prompt", "negative")
        if negative_link == positive_link or any(s.get("negative") != negative_link or not _cfg_uses_negative(s)
                                                for s in samplers):
            raise ValueError("negative_prompt requires independent negative conditioning and sampler CFG greater than 1")
        location = bindings["negative_prompt"]
        graph[location["node"]]["inputs"][location["input"]] = negative
    elif any(s.get("negative") == positive_link or not _direct_conditioning(graph, s.get("negative"), "negative")
             for s in samplers):
        raise ValueError("style_suffix requires an independent known negative conditioning branch")

    if style:
        location = bindings["prompt"]
        graph[location["node"]]["inputs"][location["input"]] += "\n" + style
