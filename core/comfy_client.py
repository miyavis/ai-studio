import json
import os
import re
import time
import urllib.error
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


COMFY_URL = (os.environ.get("COMFY_URL") or CFG.get("comfy_url") or "http://127.0.0.1:8188").rstrip("/")
COMFY_OUTPUT_DIR = (
    Path(CFG["comfy_output"])
    if CFG.get("comfy_output")
    else _derive_output(detect_python())
)
FPS = int(CFG.get("fps") or 24)
REFINE_CFG = CFG.get("refine") or {}

# Retry only safe GET requests. Retrying prompt submission could enqueue duplicate GPU jobs.
GET_RETRIES = 3
POLL_INTERVAL_INITIAL = 2.0
POLL_INTERVAL_MAX = 8.0


def _read_response(req: urllib.request.Request, timeout: int, operation: str) -> bytes:
  try:
    with urllib.request.urlopen(req, timeout=timeout) as resp:
      return resp.read()
  except urllib.error.HTTPError as e:
    detail = e.read().decode("utf-8", errors="replace")[:1000]
    raise RuntimeError(f"{operation}失败：HTTP {e.code} {e.reason}" + (f"；响应：{detail}" if detail else "")) from e
  except urllib.error.URLError as e:
    raise RuntimeError(f"{operation}失败：无法连接 ComfyUI（{e.reason}）") from e


def _get_json(url: str, timeout: int, operation: str, retries: int = GET_RETRIES) -> dict:
  """GET JSON with bounded retries for transient network/server failures."""
  delay = 1.0
  last_error = None
  for attempt in range(retries + 1):
    req = urllib.request.Request(url, method="GET")
    try:
      raw = _read_response(req, timeout, operation)
      try:
        return json.loads(raw.decode("utf-8"))
      except (UnicodeDecodeError, json.JSONDecodeError) as e:
        raise RuntimeError(f"{operation}返回了无效 JSON：{e}") from e
    except RuntimeError as e:
      last_error = e
      # HTTP errors are surfaced with the status code; retry only transient statuses.
      match = re.search(r"HTTP (\d{3})", str(e))
      status = int(match.group(1)) if match else None
      transient = status == 429 or (status is not None and 500 <= status < 600)
      # Connection failures are also transient; malformed JSON and other 4xx are not.
      transient = transient or "无法连接 ComfyUI" in str(e)
      if not transient or attempt >= retries:
        raise
      time.sleep(delay)
      delay = min(delay * 2, 8.0)
  raise last_error  # pragma: no cover - loop always returns or raises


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
  if not img_path.is_file():
    raise FileNotFoundError(f"待上传图片不存在：{img_path}")
  boundary = "----ComfyUIBoundary" + os.urandom(16).hex()
  data = [
      f"--{boundary}\r\n".encode(),
      (
          'Content-Disposition: form-data; name="image";'
          f' filename="{img_path.name}"\r\n'
      ).encode("utf-8"),
      b"Content-Type: application/octet-stream\r\n\r\n",
      img_path.read_bytes(),
      f"\r\n--{boundary}--\r\n".encode(),
  ]
  req = urllib.request.Request(
      f"{COMFY_URL}/upload/image",
      data=b"".join(data),
      headers={"Content-Type": f"multipart/form-data; boundary={boundary}"},
  )
  raw = _read_response(req, 30, f"上传图片 {img_path.name}")
  try:
    return json.loads(raw.decode("utf-8"))["name"]
  except (UnicodeDecodeError, json.JSONDecodeError, KeyError) as e:
    raise RuntimeError(f"上传图片 {img_path.name} 后，ComfyUI 返回内容无效") from e


def queue_prompt(wf: dict) -> str:
  data = json.dumps({"prompt": wf}).encode("utf-8")
  req = urllib.request.Request(
      f"{COMFY_URL}/prompt", data=data, headers={"Content-Type": "application/json"}
  )
  raw = _read_response(req, 30, "提交 ComfyUI 工作流")
  try:
    return json.loads(raw.decode("utf-8"))["prompt_id"]
  except (UnicodeDecodeError, json.JSONDecodeError, KeyError) as e:
    raise RuntimeError("提交工作流后，ComfyUI 未返回有效 prompt_id") from e


def wait_for_completion(prompt_id: str, timeout_sec: int = 1200) -> dict:
  """Poll task history with bounded transient-error retries and adaptive intervals."""
  deadline = time.monotonic() + timeout_sec
  interval = POLL_INTERVAL_INITIAL
  while True:
    remaining = deadline - time.monotonic()
    if remaining <= 0:
      raise TimeoutError(
          f"ComfyUI 任务 {prompt_id} 超时（>{timeout_sec}s），请检查显存或后台日志。"
      )
    try:
      history = _get_json(
          f"{COMFY_URL}/history/{prompt_id}",
          timeout=max(1, min(15, int(remaining))),
          operation=f"查询 ComfyUI 任务 {prompt_id}",
      )
    except RuntimeError as e:
      # Preserve the deadline while allowing brief network/server interruptions.
      if time.monotonic() + interval >= deadline:
        raise RuntimeError(f"查询任务 {prompt_id} 失败：{e}") from e
      time.sleep(min(interval, max(0, deadline - time.monotonic())))
      interval = min(interval * 1.5, POLL_INTERVAL_MAX)
      continue

    if prompt_id in history:
      item = history[prompt_id]
      status = item.get("status", {})
      if status.get("status_str") == "error":
        msgs = status.get("messages", [])
        raise RuntimeError(f"ComfyUI 节点执行报错: {msgs}")
      return item

    time.sleep(min(interval, max(0, deadline - time.monotonic())))
    interval = min(interval * 1.25, POLL_INTERVAL_MAX)
