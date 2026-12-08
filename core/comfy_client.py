import json
import os
import re
import time
import urllib.request
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent

def _load_cfg() -> dict:
  p = BASE_DIR / "config.json"
  if not p.exists():
    return {}
  try:
    return json.loads(p.read_text(encoding="utf-8-sig"))
  except Exception:
    print("  [提示] config.json 解析失败，改用默认值 / 自动探测")
    return {}

CFG = _load_cfg()

def detect_python() -> str:
  cand = CFG.get("aki_python") or os.environ.get("COMFY_PYTHON") or ""
  if cand and Path(cand).exists():
    return cand
  for drv in ("E", "D", "C", "F", "G"):
    root = Path(f"{drv}:\\")
    if not root.exists():
      continue
    for d in root.glob("ComfyUI-aki*"):
      exe = d / "python" / "python.exe"
      if exe.exists():
        return str(exe)
  return ""

def _derive_output(py_path: str) -> Path:
  if py_path:
    return Path(py_path).resolve().parent.parent / "ComfyUI" / "output"
  return BASE_DIR

COMFY_URL = os.environ.get("COMFY_URL") or CFG.get("comfy_url") or "http://127.0.0.1:8188"
COMFY_OUTPUT_DIR = (
    Path(CFG["comfy_output"])
    if CFG.get("comfy_output")
    else _derive_output(detect_python())
)
FPS = int(CFG.get("fps") or 24)
REFINE_CFG = CFG.get("refine") or {}

def load_json_tolerant(path: Path) -> dict:
  raw = path.read_text(encoding="utf-8-sig")
  try:
    return json.loads(raw)
  except json.JSONDecodeError:
    cleaned = re.sub(r",\s*([}\]])", r"\1", raw)
    try:
      return json.loads(cleaned)
    except json.JSONDecodeError as e:
      raise ValueError(
          f"JSON 语法解析失败（第 {e.lineno} 行第 {e.colno} 列）：{e.msg}\n"
          "请检查豆包生成的 project.json 是否包含未转义的英文双引号或缺失括号。"
      ) from e

def resolve_target_dir(argv: list, sub_root: Path, hint_example: str) -> Path:
  if len(argv) > 1:
    p = Path(argv[1]).resolve()
    if p.is_file() and p.name == "project.json":
      return p.parent
    if p.is_dir() and (p / "project.json").exists():
      return p
    raise FileNotFoundError(f"拖入的路径中未找到 project.json: {p}")

  sub_root.mkdir(parents=True, exist_ok=True)
  candidates = list(sub_root.rglob("project.json"))
  if not candidates:
    raise FileNotFoundError(
        f"未在 {sub_root.relative_to(BASE_DIR)} 下找到任何 project.json！\n"
        f"请先建立目录（如 {hint_example}）后再运行。"
    )
  return max(candidates, key=lambda f: f.stat().st_mtime).parent

def free_vram():
  try:
    data = json.dumps({"unload_models": True, "free_memory": True}).encode("utf-8")
    req = urllib.request.Request(
        f"{COMFY_URL}/free", data=data, headers={"Content-Type": "application/json"}
    )
    with urllib.request.urlopen(req, timeout=10) as resp:
      resp.read()
    time.sleep(1)
  except Exception as e:
    print(f"  [提示] 释放缓存返回: {e}")

def upload_image(img_path: Path) -> str:
  boundary = "----WebKitFormBoundary7MA4YWxkTrZu0gW"
  data = [
      f"--{boundary}".encode(),
      (
          'Content-Disposition: form-data; name="image";'
          f' filename="{img_path.name}"'
      ).encode(),
      b"Content-Type: image/png\r\n",
      img_path.read_bytes(),
      f"--{boundary}--\r\n".encode(),
  ]
  body = b"\r\n".join(data)
  req = urllib.request.Request(
      f"{COMFY_URL}/upload/image",
      data=body,
      headers={"Content-Type": f"multipart/form-data; boundary={boundary}"},
  )
  with urllib.request.urlopen(req, timeout=30) as resp:
    return json.loads(resp.read().decode("utf-8"))["name"]

def queue_prompt(wf: dict) -> str:
  data = json.dumps({"prompt": wf}).encode("utf-8")
  req = urllib.request.Request(
      f"{COMFY_URL}/prompt", data=data, headers={"Content-Type": "application/json"}
  )
  with urllib.request.urlopen(req, timeout=30) as resp:
    return json.loads(resp.read().decode("utf-8"))["prompt_id"]

def wait_for_completion(prompt_id: str, timeout_sec: int = 1200) -> dict:
  start_t = time.time()
  while True:
    if time.time() - start_t > timeout_sec:
      raise TimeoutError(f"ComfyUI 任务 {prompt_id} 超时（>{timeout_sec}s），请检查显存或后台日志。")
    with urllib.request.urlopen(f"{COMFY_URL}/history/{prompt_id}", timeout=15) as resp:
      history = json.loads(resp.read().decode("utf-8"))
      if prompt_id in history:
        item = history[prompt_id]
        status = item.get("status", {})
        if status.get("status_str") == "error":
          msgs = status.get("messages", [])
          raise RuntimeError(f"ComfyUI 节点执行报错: {msgs}")
        return item
    time.sleep(2)
