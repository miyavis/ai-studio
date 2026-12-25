"""Validated project-local music intent and public audio route inventory."""
from __future__ import annotations

import math
import re
from dataclasses import dataclass

from ai_studio.core.media.tags import BPM_TAG_RE, KEY_TAG_RE, VOCAL_CONFLICT_RE

MODES = ("song", "instrumental", "sfx")
MAX_SEED = (1 << 53) - 1
_TEMPLATE = "https://github.com/Comfy-Org/workflow_templates/blob/main/templates/"
_ACE_STEP = "https://huggingface.co/ACE-Music/Ace-Step1.5"
_ACE_SPLIT = (
    "text_encoders/qwen_0.6b_ace15.safetensors",
    "text_encoders/qwen_1.7b_ace15.safetensors",
    "vae/ace_1.5_vae.safetensors",
)


class MusicError(ValueError):
    """An invalid or stale plan, unsupported route, or unproven audio source."""


@dataclass(frozen=True)
class Route:
    label: str
    family: str
    modes: tuple[str, ...]
    weights: tuple[str, ...]
    template: str
    license_url: str
    weights_url: str
    max_seconds: int
    duration_semantics: str = "target"

    def public(self, route_id):
        return {"route_id": route_id, "label": self.label, "modes": list(self.modes),
                "weights": list(self.weights), "template_url": _TEMPLATE + self.template,
                "license_url": self.license_url, "weights_url": self.weights_url,
                "max_seconds": self.max_seconds, "duration_semantics": self.duration_semantics,
                "availability": "unchecked", "lora_supported": self.family == "ace-step"}


def _ace(label, checkpoint, template, *, aio=False):
    return Route(label, "ace-step", MODES[:2], (checkpoint,) if aio else (checkpoint, *_ACE_SPLIT),
                 template, _ACE_STEP, "https://huggingface.co/Comfy-Org/ACE-Step-1.5", 240)


def _stable(label, name, mode, seconds):
    # Distilled native checkpoints share the same direct conditioning/LCM path.
    return Route(label, "stable-audio", (mode,),
                 (f"checkpoints/stable_audio_3_{name}.safetensors", "text_encoders/t5gemma_b_b_ul2.safetensors"),
                 "audio_stable_audio_3_medium.json", "https://stability.ai/license",
                 "https://huggingface.co/Comfy-Org/stable-audio-3", seconds)


ROUTES = {
    "ace-step-turbo": _ace("ACE-Step 1.5 Turbo", "checkpoints/ace_step_1.5_turbo_aio.safetensors",
                         "audio_ace_step_1_5_split.json", aio=True),
    "ace-step-xl-turbo": _ace("ACE-Step 1.5 XL Turbo", "diffusion_models/acestep_v1.5_xl_turbo_bf16.safetensors",
                            "audio_ace_step_1_5_split.json"),
    "ace-step-xl-sft": _ace("ACE-Step 1.5 XL SFT", "diffusion_models/acestep_v1.5_xl_sft_bf16.safetensors",
                          "audio_ace_step1_5_xl_sft.json"),
    "ace-music-flash": Route(
        "ACE Music V1 Flash INT8", "ace-music", MODES[:2],
        ("checkpoints/ace_music_v1_flash_int8_convrot.safetensors",), "audio_ace_music_flash.json",
        "https://huggingface.co/ACE-Music/ACE-Music-V1-Flash/blob/main/LICENSE",
        "https://huggingface.co/Comfy-Org/ACE-Music-V1-Flash", 300, "upper_bound"),
    "minimax-music-3": Route(
        "MiniMax-Music3 INT8", "minimax", ("song",),
        ("diffusion_models/minimax_music3_dit_int8_convrot.safetensors",
         "text_encoders/minimax_music3_text_encoder_pruned_int8_convrot.safetensors",
         "vae/minimax_music3_dav.safetensors"), "audio_minimax_music_3.json",
        "https://huggingface.co/MiniMaxAI/MiniMax-Music3/blob/main/LICENSE",
        "https://huggingface.co/Comfy-Org/MiniMax-Music-3", 300, "upper_bound"),
    "stable-audio-3-medium": _stable("Stable Audio 3 Medium", "medium", "instrumental", 240),
    "stable-audio-3-small-music": _stable("Stable Audio 3 Small Music", "small_music", "instrumental", 120),
    "stable-audio-3-small-sfx": _stable("Stable Audio 3 Small SFX", "small_sfx", "sfx", 30),
}


def routes():
    return [route.public(route_id) for route_id, route in ROUTES.items()]


def need(condition, message):
    if not condition:
        raise MusicError(message)


def _text(cfg, key, limit, default=""):
    value = cfg.get(key, default)
    need(isinstance(value, str) and len(value) <= limit and "\x00" not in value, f"无效的 music.{key}")
    return value.strip()


def _lyrics(s):
    return s and not re.fullmatch(r"\[instrumental\]", s, flags=re.I)


def intent(project, route_id, mode):
    need(isinstance(route_id, str) and route_id in ROUTES, "未知音乐模型路线")
    route = ROUTES[route_id]
    need(mode in route.modes, f"{route.label} 不支持当前音乐用途")
    cfg = project.get("music")
    need(isinstance(cfg, dict), "project.json 缺少 music 配置")
    lyrics = _text(cfg, "lyrics", 16000)
    need(bool(_lyrics(lyrics)) if mode == "song" else not _lyrics(lyrics),
         "歌曲路线必须提供已确认的原创歌词；器乐、音效路线不能丢弃现有歌词")
    if mode == "song":
        need(any(line.strip() and not line.strip().startswith("[") for line in lyrics.splitlines()),
             "歌曲路线需要非空唱词")
    duration = cfg.get("duration")
    need(type(duration) in (int, float) and 1 <= duration <= route.max_seconds and math.isfinite(duration),
         f"{route.label} 需要 1 至 {route.max_seconds} 秒的 music.duration")
    bpm = cfg.get("bpm", 0)
    need(type(bpm) is int and (bpm == 0 or 10 <= bpm <= 300), "music.bpm 必须为 0 或 10 至 300 的整数")
    keyscale = _text(cfg, "keyscale", 64)
    timesignature = _text(cfg, "timesignature", 1, "4")
    need(timesignature in {"2", "3", "4", "6"}, "music.timesignature 必须是 2、3、4 或 6")
    language = _text(cfg, "language", 16)
    language = language or ("zh" if re.search(r"[\u3400-\u9fff]", lyrics) else "unknown")
    tags = ", ".join(x for x in [_text(cfg, "tags", 4096), _text(cfg, "tags_extra", 2048)] if x)
    if route.family == "ace-step":
        if mode == "song":
            tags = VOCAL_CONFLICT_RE.sub("", tags).strip(", ")
        if bpm:
            tags = BPM_TAG_RE.sub("", tags).strip(", ")
        if keyscale:
            tags = KEY_TAG_RE.sub("", tags).strip(", ")
    need(bool(tags), "music.tags 必须包含明确的原创音乐描述")
    seed = cfg.get("seed")
    need(seed is None or type(seed) is int and 0 <= seed <= MAX_SEED, "music.seed 超出整数范围")
    from .lora import pin
    adapter = pin(cfg.get("lora"), route_id)
    result = {"route_id": route_id, "mode": mode, "lyrics": lyrics if mode == "song" else "",
            "duration": float(duration), "tags": tags, "bpm": bpm, "keyscale": keyscale,
            "language": language if mode == "song" else "unknown", "timesignature": timesignature}
    # Keep pre-LoRA intent hashes stable for projects with the feature disabled.
    if adapter is not None:
        result["lora"] = adapter
    return result


def effective_seed(project, seed, *, randomize):
    import secrets
    if seed is None:
        seed = project["music"].get("seed")
    if seed is None:
        seed = secrets.randbits(53) if randomize else 0
    need(type(seed) is int and 0 <= seed <= MAX_SEED, "seed 必须是 0 至 2^53-1 的整数")
    return seed
