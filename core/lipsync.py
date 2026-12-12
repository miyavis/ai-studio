"""Optional audio-driven lip-sync for key speaking shots (LongCat 1.5, 480P).

Only explicitly selected shots are processed. The rest are covered by shot
design (back / side / hand / insert shots), so no lip-sync is needed.
"""
import os
import time
from pathlib import Path

from .comfy_client import CFG, COMFY_OUTPUT_DIR, queue_prompt, wait_for_completion
from .media_utils import run_ffmpeg

LIPSYNC_CFG = CFG.get("lipsync") or {}

# Fallback wording only; project.json normally supplies the real description.
DEFAULT_POSITIVE = (
    "A character facing the camera and speaking, clear facial features, "
    "cinematic lighting, detailed face, stable framing"
)
DEFAULT_NEGATIVE = (
    "low quality, blurry, deformed, extra limbs, bad hands, watermark, text")
SPEAKING_SUFFIX = "speaking, lips moving with the spoken line"


def enabled() -> bool:
  return bool(LIPSYNC_CFG.get("enabled", False))


def fallback_enabled() -> bool:
  return bool(LIPSYNC_CFG.get("fallback_on_error", True))


def selected_ids(project: dict | None = None) -> set:
  """Which shots get lip-sync is a per-project decision, not a machine setting.

  project.json may declare `{"lipsync": {"shot_ids": [...]}}` and/or mark
  individual shots with `"lipsync": true`. Global config only holds parameters.
  """
  project = project or {}
  declared = project.get("lipsync") or {}
  ids = {int(i) for i in declared.get("shot_ids", [])}
  for shot in project.get("shots", []) or []:
    if shot.get("lipsync") is True:
      ids.add(int(shot["shot_id"]))
  return ids


def positive_prompt(project: dict | None = None) -> str:
  """Text prompt for the lip-sync model, derived from the project itself.

  `project.json` may override it with `lipsync.positive_prompt`; otherwise it
  is assembled from `character_anchor` + `style_suffix`, so any character or
  art style works without touching this module.
  """
  project = project or {}
  declared = project.get("lipsync") or {}
  override = str(declared.get("positive_prompt", "") or "").strip()
  if override:
    return override
  parts = [
      str(project.get("character_anchor", "") or "").strip(),
      str(project.get("style_suffix", "") or "").strip(),
  ]
  parts = [p for p in parts if p]
  if not parts:
    return DEFAULT_POSITIVE
  return f"{' '.join(parts)}, {SPEAKING_SUFFIX}"


def negative_prompt(project: dict | None = None) -> str:
  project = project or {}
  declared = project.get("lipsync") or {}
  override = str(declared.get("negative_prompt", "") or "").strip()
  if override:
    return override
  return str(project.get("negative_prompt", "") or "").strip() or DEFAULT_NEGATIVE


def frames_for(duration: float, fps: int) -> int:
  """LongCat groups audio by 4 after dropping the first frame: N-1 % 4 == 0."""
  n = max(5, int(round(float(duration) * fps)))
  while (n - 1) % 4 != 0:
    n += 1
  return n


def _input_dir() -> Path:
  return COMFY_OUTPUT_DIR.parent / "input"


def _prepare_inputs(keyframe: Path, voice: Path, width: int, height: int,
                    frames: int, fps: int, stamp: str) -> tuple[str, str]:
  input_dir = _input_dir()
  input_dir.mkdir(parents=True, exist_ok=True)
  kf_name = f"lip_kf_{stamp}.png"
  voice_name = f"lip_voice_{stamp}.wav"
  run_ffmpeg([
      "-y", "-hide_banner", "-loglevel", "error", "-i", str(keyframe),
      "-vf", f"scale={width}:{height}:force_original_aspect_ratio=decrease,"
             f"pad={width}:{height}:(ow-iw)/2:(oh-ih)/2",
      "-frames:v", "1", str(input_dir / kf_name),
  ], check=True)
  # Leave a small margin so int(audio_duration * fps) does not fall one frame short.
  seconds = frames / float(fps) + 0.02
  run_ffmpeg([
      "-y", "-hide_banner", "-loglevel", "error", "-i", str(voice),
      "-af", f"apad=whole_dur={seconds:.6f}", "-t", f"{seconds:.6f}",
      "-ar", "44100", "-ac", "2", str(input_dir / voice_name),
  ], check=True)
  return kf_name, voice_name


def build_prompt(kf_name: str, voice_name: str, frames: int, fps: int,
                 stamp: str, project: dict | None = None) -> dict:
  model = str(LIPSYNC_CFG.get(
      "model", "LongCat\\LongCat-Avatar-15_comfy-Q3_K_M.gguf"))
  blocks = int(LIPSYNC_CFG.get("block_swap", 15))
  audio_cfg = float(LIPSYNC_CFG.get("audio_cfg", 3.0))
  nodes = {}

  def add(nid, ct, inputs):
    nodes[str(nid)] = {"class_type": ct, "inputs": inputs}

  add(1, "LoadAudio", {"audio": voice_name})
  add(2, "WhisperModelLoader", {
      "model": "model.safetensors", "base_precision": "fp16",
      "load_device": "offload_device"})
  add(3, "LongCatAvatarWhisperEmbeds", {
      "whisper_model": ["2", 0], "audio_1": ["1", 0],
      "normalize_loudness": True, "num_frames": frames + 4, "fps": fps,
      "audio_scale": 1.0, "audio_cfg_scale": audio_cfg,
      "multi_audio_type": "para"})
  add(4, "WanVideoVAELoader", {
      "model_name": "Wan2_1_VAE_bf16.safetensors", "precision": "bf16",
      "use_cpu_cache": True, "verbose": False})
  add(5, "LoadImage", {"image": kf_name, "upload": "image"})
  add(6, "WanVideoEncode", {
      "vae": ["4", 0], "image": ["5", 0], "enable_vae_tiling": False,
      "tile_x": 272, "tile_y": 272, "tile_stride_x": 144, "tile_stride_y": 128,
      "noise_aug_strength": 0.0, "latent_strength": 1.0})
  add(7, "WanVideoLongCatAvatarExtendEmbeds", {
      "prev_latents": ["6", 0], "audio_embeds": ["3", 0],
      "num_frames": frames, "overlap": 1, "frames_processed": 0,
      "if_not_enough_audio": "pad_with_start", "ref_frame_index": 10,
      "ref_mask_frame_range": 3, "ref_latent": ["6", 0]})
  add(8, "WanVideoTextEncodeCached", {
      "model_name": "umt5-xxl-enc-fp8_e4m3fn.safetensors", "precision": "bf16",
      "positive_prompt": positive_prompt(project),
      "negative_prompt": negative_prompt(project),
      "quantization": "fp8_e4m3fn", "use_disk_cache": True, "device": "gpu"})
  add(9, "WanVideoBlockSwap", {
      "blocks_to_swap": blocks, "offload_img_emb": False, "offload_txt_emb": False,
      "use_non_blocking": False, "vace_blocks_to_swap": 0,
      "prefetch_blocks": 0, "block_swap_debug": False})
  add(10, "WanVideoModelLoader", {
      "model": model, "base_precision": "bf16", "quantization": "disabled",
      "load_device": "offload_device", "attention_mode": "sageattn",
      "block_swap_args": ["9", 0]})
  add(11, "WanVideoSchedulerv2", {
      "scheduler": "longcat_distill_euler", "steps": 8, "shift": 12.0,
      "start_step": 0, "end_step": -1})
  add(12, "WanVideoSamplerv2", {
      "model": ["10", 0], "image_embeds": ["7", 0], "cfg": 1.0,
      "seed": 20251212, "force_offload": True, "scheduler": ["11", 0],
      "text_embeds": ["8", 0]})
  add(13, "WanVideoDecode", {
      "vae": ["4", 0], "samples": ["12", 0], "enable_vae_tiling": False,
      "tile_x": 272, "tile_y": 272, "tile_stride_x": 144, "tile_stride_y": 128})
  add(14, "VHS_VideoCombine", {
      "images": ["13", 0], "frame_rate": fps, "loop_count": 0,
      "filename_prefix": f"lip/lip_{stamp}", "format": "video/h264-mp4",
      "pingpong": False, "save_output": True, "audio": ["1", 0]})
  return nodes


def run_lipsync(keyframe: Path, voice: Path, dst: Path, duration: float,
                fps: int, project: dict | None = None) -> bool:
  """Render a lip-synced replacement for one shot. Never touches dst on failure."""
  frames = frames_for(duration, fps)
  stamp = f"{int(time.time())}_{os.getpid()}"
  kf_name, voice_name = _prepare_inputs(
      keyframe, voice, int(LIPSYNC_CFG.get("width", 480)),
      int(LIPSYNC_CFG.get("height", 864)), frames, fps, stamp)
  prompt = build_prompt(kf_name, voice_name, frames, fps, stamp, project)
  pid = queue_prompt(prompt)
  print(f"  -> 对口型任务已提交：{pid}（{frames} 帧）", flush=True)
  hist = wait_for_completion(pid, timeout_sec=1800)
  for _nid, out in hist.get("outputs", {}).items():
    for key in ("gifs", "videos"):
      for item in out.get(key) or []:
        src = COMFY_OUTPUT_DIR / item.get("subfolder", "") / item["filename"]
        if not src.is_file():
          continue
        tmp = dst.with_name(f"{dst.stem}_lip.tmp.mp4")
        tmp.write_bytes(src.read_bytes())
        os.replace(tmp, dst)
        return True
  raise RuntimeError("未捕获到对口型视频输出")
