"""Pinned local Qwen3-TTS voice-design and preset graph preparation only."""
from __future__ import annotations

import json
from pathlib import Path

from ai_studio.core.asset_tasks.ledger import storage
from .director_init import _read, _BASE

_TEMPLATES = {
    "design": ("tts_qwen3_api.json",
               "dddd62313d300cdc45600817df62960a8f6104c98d97cdaec91e2c2842b546e9",
               "voice_design", "VoiceDesign"),
    "custom": ("tts_qwen3_custom_api.json",
               "93beac3bf3f9aad7095b29e4d3e2f39cb40f18716ecfa2dfaa0632e4aa6339c8",
               "custom_voice", "CustomVoice"),
}
_MODEL_FILES = (
    "config.json", "generation_config.json", "merges.txt", "model.safetensors",
    "preprocessor_config.json", "tokenizer_config.json", "vocab.json",
    "speech_tokenizer/config.json", "speech_tokenizer/configuration.json",
    "speech_tokenizer/model.safetensors", "speech_tokenizer/preprocessor_config.json",
)
_CHINESE = {"Vivian", "Serena", "Uncle_Fu", "Dylan", "Eric"}


def text(value, label, limit=2048):
    storage.fail(isinstance(value, str) and 0 < len(value) <= limit and bool(value.strip())
                 and all(c.isprintable() or c in "\n\r\t" for c in value),
                 f"{label} 必须为非空、有界的作者文本")
    return value.strip()


def model_files(model_dir, mode):
    """Make the loader take its full-local-model branch, never initiate a fetch.

    The official pinned custom node detects speech_tokenizer under an explicit
    local model path. We require the full published layout and model type before
    staging; this checks presence/type, not cryptographic weight contents.
    """
    storage.fail(mode in _TEMPLATES, "声线模型须明确指定 design/custom")
    path = Path(model_dir)
    storage.fail(path.is_absolute(), "必须明确提供本机完整 Qwen3-TTS 模型目录")
    root = storage.root_path(path)
    config = json.loads(_read(root, "config.json", 1 << 20))
    storage.fail(isinstance(config, dict) and config.get("model_type") == "qwen3_tts"
                 and config.get("tts_model_size") == "1b7"
                 and config.get("tts_model_type") == _TEMPLATES[mode][2],
                 "本地 Qwen3-TTS config 与所选 1.7B 声线路线不匹配")
    files = {}
    for rel in _MODEL_FILES:
        p = storage.checked(root, rel)
        info = p.stat()
        storage.fail(info.st_size > 0, "不完整的本地模型文件: " + rel)
        files[rel] = {"size": info.st_size, "mtime_ns": info.st_mtime_ns}
    return root, files


def graph(project, shot, draft, model_dir, mode, seed, prefix):
    engine = project.get("tts_engine", "qwen3")
    storage.fail(project.get("tts_enabled", True) is not False
                 and isinstance(engine, str) and engine.lower() == "qwen3",
                 "作者已禁用本地 Qwen3-TTS；可显式导入已有授权音频，不回退云端")
    storage.fail(mode in _TEMPLATES, "声线模型须明确指定 design/custom")
    file, pin, field, repo = _TEMPLATES[mode]
    model, files = model_files(model_dir, mode)
    raw = _read(_BASE, "workflows/audio/" + file, 1 << 20)
    if storage.sha(raw) != pin:
        raw = raw.replace(b"\r\n", b"\n")
    storage.fail(storage.sha(raw) == pin, "已安装 Qwen3-TTS 工作流模板与审定版本不同")
    template = json.loads(raw)
    voice_field = "voice_design" if mode == "design" else "voice_presets"
    voices = project.get(voice_field)
    storage.fail(isinstance(voices, dict), f"缺少明确作者字段 {voice_field}")
    speaker = draft["speaker"]
    voice = text(voices.get(speaker), f"{voice_field}.{speaker}", 1024)
    emotion = shot.get("emotion", "")
    storage.fail(isinstance(emotion, str), "镜头 emotion 必须是作者文本")
    emotion = text(emotion, "emotion", 512) if emotion.strip() else ""
    if mode == "custom":
        storage.fail(voice in _CHINESE, "当前中文 Qwen3 CustomVoice 需明确选择受支持的原生中文预设")
        instruct = emotion
        template["14"]["inputs"]["speaker"] = voice
    else:
        instruct = voice + ("，当前语气情绪：" + emotion if emotion else "")
    if seed is None:
        base = project.get("voice_seed", 880000)
        storage.fail(type(base) is int and 0 <= base < 2**63, "voice_seed 无效")
        seed = (base + int(storage.sha(speaker.encode("utf-8"))[:12], 16)) % 2**63
    storage.fail(type(seed) is int and 0 <= seed < 2**63, "seed 必须是非负整数")
    template["10"]["inputs"]["text"] = text(shot.get("narration"), "narration")
    template["11"]["inputs"]["text"] = instruct
    template["13"]["inputs"]["local_model_path"] = str(model)
    template["14"]["inputs"].update(seed=seed, language="Chinese")
    # Shared local audio history verifier uses one declared sink ID 90.
    template["90"] = template.pop("12")
    template["90"]["inputs"]["filename_prefix"] = prefix
    compiled = {key: {"class_type": node["class_type"], "inputs": node["inputs"]}
                for key, node in template.items()}
    return compiled, {"voice_route": mode, "speaker": speaker, "seed": seed,
                      "model_directory": str(model), "model_files": files,
                      "template_sha256": pin, "model_repo": f"Qwen/Qwen3-TTS-12Hz-1.7B-{repo}"}
