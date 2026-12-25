"""Input boundaries for the optional, image-only MV first/last-frame route."""
import hashlib
import json
from dataclasses import dataclass
from ai_studio.core.media.utils import media_dur
import math
import shutil
from ai_studio.core.cache.render import workflow_signature
from pathlib import Path, PureWindowsPath


def mv_soundtrack(project, work_dir):
  """Only an explicitly named existing track is eligible; never start a music job."""
  source = (project.get("music") or {}).get("source_file")
  if source is None and project.get("compose", True) is False:
    return None
  if not isinstance(source, str) or not source.strip():
    raise ValueError("MV FL2VA 合成需要 music.source_file 指定已有音轨；仅导出镜头可设 compose=false")
  raw = Path(source)
  if raw.is_absolute() or PureWindowsPath(source).drive or ":" in source:
    raise ValueError("music.source_file 必须是项目内的相对路径")
  root = Path(work_dir).resolve()
  resolved = (root / raw).resolve()
  if not resolved.is_relative_to(root) or resolved.suffix.lower() not in {
      ".wav", ".flac", ".mp3", ".m4a", ".aac", ".ogg", ".opus", ".aif", ".aiff"}:
    raise ValueError("music.source_file 必须是项目内已有音频")
  if not resolved.is_file():
    raise FileNotFoundError(f"music.source_file 不存在：{source}")
  return resolved


def _track_content(path):
  h, size = hashlib.sha256(), 0
  with Path(path).open("rb") as source:
    for data in iter(lambda:source.read(1024*1024),b""):
      h.update(data)
      size += len(data)
  return h.hexdigest(), size


@dataclass(frozen=True)
class MVSoundtrackSnapshot:
  path: Path
  sha256: str
  size: int
  duration: float

  def _verify(self, path, fps):
    expected = (self.sha256,self.size)
    try:
      if _track_content(path) == expected:
        duration = media_dur(path)
        if (math.isfinite(duration) and duration > 0 and
            abs(duration-self.duration) <= .5/fps and _track_content(path) == expected):
          return
    except OSError:
      pass
    raise RuntimeError("MV 已有音轨内容或时长发生变化；请重新规划镜头并审核")

  def require_current(self, path, fps):
    if Path(path).resolve() != self.path:
      raise RuntimeError("MV 已有音轨路径发生变化；请重新规划镜头并审核")
    self._verify(path,fps)

  def staged_copy(self, folder, fps):
    self.require_current(self.path,fps)
    path = Path(folder) / ("soundtrack" + self.path.suffix)
    shutil.copy2(self.path,path)
    self._verify(path,fps)
    return path


def freeze_mv_soundtrack(path, fps):
  path = Path(path).resolve()
  sha, size = _track_content(path)
  duration = media_dur(path)
  if not size or not math.isfinite(duration) or duration <= 0:
    raise RuntimeError("MV 已有音轨没有有效时长")
  snapshot = MVSoundtrackSnapshot(path,sha,size,duration)
  snapshot.require_current(path,fps)
  return snapshot


def validate_mv_slots(durations, fps):
  """Reject impossible delivery slots before drawing either endpoint."""
  from ai_studio.core.comfy.h3_grid import H3_MAX_FRAMES
  from ai_studio.core.prompts.h3 import mv_mix_frames
  frames = mv_mix_frames(durations, sum(durations), fps)
  if any(n < 2 or n > H3_MAX_FRAMES for n in frames):
    raise ValueError(f"MV FL2VA 时槽必须介于 2–{H3_MAX_FRAMES} 帧，以完整保留首尾；请调整时长或拆镜")


def validate_visual_graph(wf, fps):
  """Reject accidental AV template substitution before any image upload."""
  directors = [(k, n["inputs"]) for k,n in wf.items() if n.get("class_type") == "MiniMaxH3Director"]
  muxes = [(k,n["inputs"]) for k,n in wf.items() if n.get("class_type") == "CreateVideo"]
  saves = [n["inputs"] for n in wf.values() if n.get("class_type") == "SaveVideo"]
  # Only the checked H3 visual graph's nodes; no parallel previews, audio
  # writers, alternate video renderers or unverified custom output sinks.
  allowed = {"UNETLoader","CLIPLoader","VAELoader","PathchSageAttentionKJ",
             "MiniMaxH3MemoryEfficientSageAttentionPatch","Load LakonLab Adapter",
             "LoraLoaderModelOnly","MiniMaxH3SigmaShift","pi-Flow Scheduler",
             "LoadImage","MiniMaxH3DirectorGroupImageToVideo","MiniMaxH3Director",
             "CreateVideo","SaveVideo","MiniMaxH3DirectorRefine","BasicScheduler"}
  if (len(directors) != 1 or len(muxes) != 1 or len(saves) != 1 or
      any(n.get("class_type") not in allowed for n in wf.values()) or
      saves[0].get("video") != [muxes[0][0],0]):
    raise ValueError("MV FL2VA 必须仅用单一 Director、无音轨 CreateVideo 和连接该输出的唯一 SaveVideo")
  key, d = directors[0]
  mux = muxes[0][1]
  groups = [(k, n["inputs"]) for k,n in wf.items() if n.get("class_type") == "MiniMaxH3DirectorGroupImageToVideo"]
  if (len(groups) != 1 or not d.get("task_type", "").lower().startswith("fl2v") or
      d.get("i2v_groups") != [groups[0][0], 0] or "r2v_groups" in d):
    raise ValueError("MV FL2VA 需要首尾帧组直接连接单一 FL2V 导演")
  first, last = (groups[0][1].get(field) for field in ("first_frame", "last_frame"))
  if (sum(n.get("class_type") == "LoadImage" for n in wf.values()) != 2 or first == last
      or any(not isinstance(link, list) or len(link) != 2 or link[1] != 0
                          or wf.get(link[0], {}).get("class_type") != "LoadImage" for link in (first, last))):
    raise ValueError("MV FL2VA 需要独立 LoadImage 分别连接 first_frame 和 last_frame")
  t = json.loads(d["timeline_data"])
  allowed_timeline = {"version","editMode","totalFrames","frameRate","video","videoClips",
                      "global","output","runSelectEnabled","runSelection","segments","timelineMode",
                      "width","height","refMaxSize","gen","keyframes","durationSec","shots",
                      "liveTaePreview","batchDetailMode","batchWorkspaces"}
  global_data = t.get("global", {})
  video_data = t.get("video", {})
  if (set(t) - allowed_timeline or t.get("timelineMode") != "fl2v" or
      t.get("editMode") != "segment" or
      t.get("output") != {"audioMode":"mute"} or set(global_data) - {"taskType","prompt"} or
      global_data.get("taskType") != d.get("task_type") or
      set(video_data) - {"fileName","videoFile","subfolder"} or any(video_data.values()) or
      t.get("gen") not in ({},None) or any(t.get(k) not in ([], None) for k in
          ("videoClips","shots","keyframes","batchWorkspaces","segments","runSelection")) or
      any(t.get(k) for k in ("runSelectEnabled","liveTaePreview","batchDetailMode")) or
      mux.get("images") != [key, 0] or "audio" in mux or
      any(isinstance(link, list) and link == [key, 1]
          for node in wf.values() for link in node.get("inputs", {}).values())):
    raise ValueError("MV FL2VA 模板必须使用音频不解码的静默时间线且不连接音轨")
  # The clip, external group, timeline and later endpoint-preserving edit use one fps.
  d["frame_rate"] = t["frameRate"] = mux["fps"] = fps
  d["timeline_data"] = json.dumps(t, ensure_ascii=False)


class MVWorkflowChanged(RuntimeError):
  pass


@dataclass(frozen=True)
class MVGraphSnapshot:
  path: Path
  signature: str
  normalized_json: str

  def graph(self):
    return json.loads(self.normalized_json)

  def require_current(self, path):
    try:
      current = Path(path)
      if current.resolve() == self.path and workflow_signature(current) == self.signature:
        return
    except OSError:
      pass
    raise MVWorkflowChanged("MV FL2VA 工作流在预检后已变化或丢失；停止复用与提交，请重新运行")


def prepare_mv_graph(path, *, capabilities=None):
  """Preflight nodes, model selections, links and current SaveVideo layout; GET only."""
  import copy
  from ai_studio.core.comfy import client
  from ai_studio.core.production.routing import _live_checks
  path = Path(path).resolve()
  source_bytes = path.read_bytes()
  source_signature = hashlib.sha256(source_bytes).hexdigest()[:24]
  graph = json.loads(source_bytes)
  validate_visual_graph(graph, client.FPS)
  caps = capabilities if capabilities is not None else client._get_json(
      f"{client.endpoint()}/object_info", timeout=20, operation="MV FL2VA 工作流预检", retries=0)
  if not isinstance(caps, dict) or "MiniMaxH3Director" not in caps:
    raise ValueError("ComfyUI 缺少 MiniMaxH3Director")
  # Director uses BDGROUP for UI labels, not graph sockets. Accept only its
  # advertised label, then delegate real ports/model choices to the shared checker.
  director = copy.deepcopy(caps["MiniMaxH3Director"])
  for grp in ("required","optional"):
    for name, port in director["input"].get(grp, {}).items():
      if port[0] == "BDGROUP":
        default = port[1]["default"]
        if any(n["inputs"].get(name,default) != default for n in graph.values()
               if n["class_type"] == "MiniMaxH3Director"):
          raise ValueError(f"Director 控件与本机不匹配：{name}")
        port[0] = "STRING"
  if any(caps.get(n["class_type"],{}).get("output_node") is True
         for n in graph.values() if n["class_type"] != "SaveVideo"):
    raise ValueError("MV FL2VA 仅允许 SaveVideo 输出节点")
  _live_checks(caps | {"MiniMaxH3Director":director}, graph)
  snapshot = MVGraphSnapshot(path, source_signature, json.dumps(graph, ensure_ascii=False))
  snapshot.require_current(path)
  return snapshot
