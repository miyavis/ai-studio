"""Fail-closed acceptance of visual-only H3 results. Never modify the source."""
import json
import shutil
import subprocess
import tempfile
from contextlib import contextmanager
from pathlib import Path

from ai_studio.core.media.utils import ffprobe_bin


def require_ffprobe():
  probe = ffprobe_bin()
  if not probe:
    raise RuntimeError("MV FL2VA 需要安装 FFprobe 并加入 PATH，以确认视频没有音轨")
  return probe


def verify_silent_clip(path):
  path = Path(path)
  if not path.is_file() or path.stat().st_size == 0:
    raise RuntimeError("MV FL2VA 输出视频缺失或为空")
  probe = require_ffprobe()
  try:
    args = [probe,"-v","error","-protocol_whitelist","file","-show_entries",
            "format=format_name:stream=codec_type,codec_name,nb_frames,nb_read_frames:stream_disposition=attached_pic",
            "-of","json"]
    def inspected(count=False):
      result = subprocess.run(args + (["-count_frames"] if count else []) + ["-i",str(path)],
                              capture_output=True, check=True, text=True, timeout=60 if count else 30)
      info=json.loads(result.stdout)
      formats=set(info["format"]["format_name"].split(","))
      streams=info["streams"]
      if (not formats.intersection({"mov","mp4"}) or not isinstance(streams,list) or len(streams)!=1
          or streams[0]["codec_type"]!="video" or streams[0].get("codec_name") in (None,"","unknown")
          or streams[0].get("disposition",{}).get("attached_pic")!=0):
        raise ValueError("不是仅含真实视频流的 MP4/MOV 容器")
      return streams[0]
    stream=inspected()
    value=stream.get("nb_frames")
    if value in (None,"","N/A","0",0):
      value=inspected(count=True).get("nb_read_frames")
    if int(value or 0)<2:
      raise ValueError("没有可靠证明存在至少两帧视频")
  except (OSError, subprocess.SubprocessError, ValueError, TypeError, KeyError) as exc:
    raise RuntimeError(f"MV FL2VA 视频未通过纯画面检查：{path.name}（音轨/无画面/无法探测）") from exc


@contextmanager
def verified_visual_output(history, comfy_output, out_dir):
  """Validate a stable private copy before registering a candidate or promoting."""
  root = Path(comfy_output).resolve()
  outputs = []
  for node in history.get("outputs", {}).values():
    if node.get("audio") or node.get("audios"):
      raise RuntimeError("MV FL2VA 返回了意外音频输出")
    for kind in ("videos","gifs","images"):
      for item in node.get(kind, []) or []:
        path = (root / item.get("subfolder","") / item.get("filename","")).resolve()
        if not path.is_relative_to(root) or path.suffix.lower() != ".mp4" or not path.is_file():
          raise RuntimeError("MV FL2VA 返回了非预期视频文件")
        outputs.append(path)
  if len(outputs) != 1:
    raise RuntimeError("MV FL2VA 必须返回唯一 SaveVideo MP4 输出")
  with tempfile.TemporaryDirectory(prefix=".mv-verified-", dir=out_dir) as folder:
    staged = Path(folder) / "clip.mp4"
    shutil.copy2(outputs[0], staged)
    verify_silent_clip(staged)
    yield staged
