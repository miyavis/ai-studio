"""ComfyUI Director capability checks and graph bindings."""

import json
import tempfile
import urllib.request
from pathlib import Path
from ai_studio.core.comfy import client as comfy
from . import common
from ai_studio.core.media.utils import run_ffmpeg
from ai_studio.core.comfy.template import find_nodes, set_params


def _combo_options(spec):
  """Normalize both legacy enum lists and ComfyUI V3 COMBO declarations."""
  if not isinstance(spec, (list, tuple)) or not spec:
    return None
  kind = spec[0]
  if isinstance(kind, list):
    return kind
  if kind == "COMBO":
    metadata = spec[1] if len(spec) > 1 and isinstance(spec[1], dict) else {}
    options = metadata.get("options")
    return options if isinstance(options, list) else []
  return None


def _pika_workflow_preflight(wf: dict, object_info: dict) -> str:
  """Check advertised nodes and bound options before uploading Pika inputs."""
  def check(inputs, schema, cls, prefix=""):
    required = schema.get("required", {})
    specs = {**schema.get("optional", {}), **required}
    for key, spec in specs.items():
      if not isinstance(spec, (list, tuple)) or not spec:
        continue
      port = prefix + key
      value = inputs.get(port)
      kind = spec[0]
      options = _combo_options(spec)
      dynamic = kind == "COMFY_DYNAMICCOMBO_V3"
      if port not in inputs:
        # Required enum selections and selected dynamic branches must be explicit.
        # Other top-level ports are still validated by the server.
        if key in required and (prefix or options is not None or dynamic):
          raise RuntimeError(f"Pika 预检：{cls}.{port} 缺少必需输入")
        continue
      if isinstance(value, list):
        continue  # ComfyUI validates graph links.
      if options is not None:
        if value not in options:
          raise RuntimeError(f"Pika 预检：{cls}.{port} 的值 {value!r} 不在 ComfyUI 可选列表中")
      elif dynamic:
        metadata = spec[1] if len(spec) > 1 and isinstance(spec[1], dict) else {}
        selected = next((item for item in metadata.get("options", [])
                         if isinstance(item, dict) and item.get("key") == value), None)
        if selected is None:
          raise RuntimeError(f"Pika 预检：{cls}.{port} 不支持选项 {value!r}")
        check(inputs, selected.get("inputs", {}), cls, prefix=port + ".")

  task_type = None
  for node in wf.values():
    cls = node["class_type"]
    capability = object_info.get(cls)
    if not isinstance(capability, dict):
      raise RuntimeError(f"Pika 预检：本机 ComfyUI 缺少节点 {cls}")
    schema = capability.get("input", {})
    inputs = node["inputs"]
    if cls == "MiniMaxH3Director":
      specs = {**schema.get("optional", {}), **schema.get("required", {})}
      opts = _combo_options(specs.get("task_type")) or []
      task_type = next((label for label in opts
                        if isinstance(label, str) and label.startswith("r2v")), None)
      if task_type is None:
        raise RuntimeError("Pika 预检：MiniMaxH3Director 不支持 r2v 任务")
      # The running Director may advertise a different localised label.
      inputs = {**inputs, "task_type": task_type}
    check(inputs, schema, cls)
  if task_type is None:
    raise RuntimeError("Pika 预检：工作流缺少 MiniMaxH3Director")
  return task_type


def pika_task_type(workflow):
  info = comfy._get_json(f"{comfy.endpoint()}/object_info", timeout=15, operation="Pika 工作流预检", retries=0)
  return _pika_workflow_preflight(workflow, info)


def _h3_fl2v_task_type() -> str:
  fallback = "fl2v — 首尾帧生视频(First-Last Frame)"
  try:
    with urllib.request.urlopen(
        f"{comfy.endpoint()}/object_info/MiniMaxH3Director", timeout=15) as resp:
      info = json.load(resp)["MiniMaxH3Director"]
    for label in info["input"]["required"]["task_type"][0]:
      if str(label).lower().startswith("fl2v"):
        return str(label)
  except Exception:
    pass
  return fallback


def _apply_fl2va_frames(wf: dict, first_name: str, last_name: str,
                        prompt: str, duration: float, task_type: str) -> bool:
  """Wire first and last image loaders into the H3 Director FL2VA group."""
  image_nodes = find_nodes(wf, "load_image")
  group_nodes = find_nodes(wf, "i2v_group")
  if len(image_nodes) < 2 or not group_nodes:
    return False
  first = next(
      ((key, node) for key, node in image_nodes
       if "首帧" in str(node.get("_meta", {}).get("title", ""))
       or "first frame" in str(node.get("_meta", {}).get("title", "")).lower()),
      image_nodes[0],
  )
  last = next(
      ((key, node) for key, node in image_nodes
       if key != first[0] and (
           "尾帧" in str(node.get("_meta", {}).get("title", ""))
           or "last frame" in str(node.get("_meta", {}).get("title", "")).lower()
       )),
      next((pair for pair in image_nodes if pair[0] != first[0]), None),
  )
  if last is None:
    return False
  first[1].setdefault("inputs", {})["image"] = first_name
  last[1].setdefault("inputs", {})["image"] = last_name
  for _gid, node in group_nodes:
    inputs = node.setdefault("inputs", {})
    if "first_frame" not in inputs or "last_frame" not in inputs:
      return False
    inputs["first_frame"] = [first[0], 0]
    inputs["last_frame"] = [last[0], 0]
    set_params(node, "prompt", prompt)
    set_params(node, "duration", duration)
  for _key, node in find_nodes(wf, "director"):
    inputs = node.setdefault("inputs", {})
    inputs["task_type"] = task_type
    timeline = inputs.get("timeline_data")
    if isinstance(timeline, str):
      try:
        data = json.loads(timeline)
        data["timelineMode"] = "fl2v"
        data.setdefault("global", {})["taskType"] = task_type
        data.setdefault("global", {})["prompt"] = prompt
        data["durationSec"] = round(duration, 3)
        inputs["timeline_data"] = json.dumps(data, ensure_ascii=False)
      except Exception:
        pass
  return True


def _pika_ref_item(image_name: str, index: int = 0) -> dict:
  return {
      "index": index, "imageFile": image_name, "fileName": "",
      "type": "input", "subfolder": "",
  }


def _pika_audio_item(audio_name: str, index: int = 0) -> dict:
  return {
      "index": index, "audioFile": audio_name, "fileName": "",
      "type": "input", "subfolder": "",
  }


def _slice_pika_audio_reference(audio_path: Path, offset: float,
                                duration: float) -> Path:
  """Create a temporary WAV excerpt for a single MV shot's Ref2VA audio."""
  handle = tempfile.NamedTemporaryFile(prefix="pika_ref_", suffix=".wav", delete=False)
  output = Path(handle.name)
  handle.close()
  try:
    run_ffmpeg([
        "-y", "-hide_banner", "-loglevel", "error", "-i", str(audio_path),
        "-ss", f"{max(0.0, offset):.3f}", "-t", f"{max(0.1, duration):.3f}",
        "-map", "0:a:0", "-vn", "-ar", "48000", "-ac", "2",
        "-c:a", "pcm_s16le", str(output),
    ], check=True)
    return output
  except Exception:
    output.unlink(missing_ok=True)
    raise


def _apply_pika_ref2va(wf: dict, image_name: str, audio_name: str | None,
                       prompt: str, frames: int, duration: float,
                       task_type: str, shot_id: int,
                       identity_image_name: str | None = None) -> bool:
  """Populate the Pika Director timeline with one shot's image/audio references."""
  directors = find_nodes(wf, "director")
  if not directors:
    return False
  for _node_id, node in directors:
    inputs = node.setdefault("inputs", {})
    raw = inputs.get("timeline_data")
    if not isinstance(raw, str):
      return False
    try:
      timeline = json.loads(raw)
    except (TypeError, ValueError):
      return False

    refs = []
    if identity_image_name:
      refs.append(_pika_ref_item(identity_image_name, len(refs)))
    refs.append(_pika_ref_item(image_name, len(refs)))
    ref_audios = [_pika_audio_item(audio_name)] if audio_name else []
    templates = timeline.get("segments") or []
    if not templates:
      return False
    segment = json.loads(json.dumps(templates[0]))
    segment.update({
        "id": f"sh_{shot_id:03d}",
        "start": 0,
        "length": frames,
        "frameCount": frames,
        "durationSec": duration,
        "prompt": prompt,
        "taskType": task_type,
        "refs": refs,
        "refAudios": ref_audios,
        "refVideos": [],
        "genImage": {"imageFile": "", "fileName": ""},
        "startImage": None,
        "endImage": None,
        "negativePrompt": "",
        "refImageSize": "1280",
    })
    timeline["segments"] = [segment]
    timeline["timelineMode"] = "prompt_batch"
    timeline["totalFrames"] = frames
    timeline["durationSec"] = duration
    timeline["frameRate"] = int(inputs.get("frame_rate") or comfy.FPS)
    timeline["width"] = int(inputs.get("width") or 480)
    timeline["height"] = int(inputs.get("height") or 864)
    timeline["refMaxSize"] = int(inputs.get("ref_max_size") or 864)
    timeline["shots"] = []
    timeline["keyframes"] = []
    timeline["videoClips"] = []
    global_data = timeline.setdefault("global", {})
    global_data["prompt"] = ""
    global_data["refs"] = []
    global_data["refAudios"] = []
    global_data["refVideos"] = []
    global_data["taskType"] = task_type
    timeline["output"] = timeline.get("output") or {}
    timeline["output"]["audioMode"] = "generate"

    workspace = timeline.setdefault("batchWorkspaces", {}).setdefault("r2v", {})
    workspace["selectedIndex"] = 0
    workspace["editMode"] = "segment"
    workspace["segments"] = [json.loads(json.dumps(segment))]
    workspace["runSelection"] = []
    common = workspace.setdefault("globalCommon", {})
    common["commonEnabled"] = False
    common["commonCollapsed"] = False
    common["prompt"] = ""
    common["refs"] = []
    common["refAudios"] = []
    common["refVideos"] = []

    inputs["task_type"] = task_type
    inputs["global_prompt"] = ""
    inputs["total_frames"] = frames
    inputs["timeline_data"] = json.dumps(timeline, ensure_ascii=False)
  return True
