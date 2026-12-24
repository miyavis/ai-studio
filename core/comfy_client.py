import http.client
import json
import os
import re
import shutil
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Iterable, Optional

from .workflow_template import find_nodes

BASE_DIR = Path(__file__).resolve().parent.parent


class ComfyRequestError(RuntimeError):
  """ComfyUI request failure carrying status/transient metadata.

  Callers must classify via `.transient` instead of parsing the message text.
  """

  def __init__(self, message: str, *, status: Optional[int] = None, transient: bool = False):
    super().__init__(message)
    self.status = status
    self.transient = transient


class ComfyDeadlineError(TimeoutError):
  """Overall wait deadline exceeded, distinct from a single transient read timeout."""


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


def _positive_int(value, default: int, cap: Optional[int] = None) -> int:
  try:
    number = int(value)
  except (TypeError, ValueError):
    return default
  if number <= 0:
    return default
  return min(number, cap) if cap is not None else number


MAX_BATCH_SIZE = 8
BATCH_SIZE = _positive_int(CFG.get("batch_size"), 2, MAX_BATCH_SIZE)
POLL_HISTORY_LIMIT = _positive_int(CFG.get("poll_history_limit"), 0) or None


def batched(items: Iterable, size: Optional[int] = None):
  """Split tasks into bounded batches; never larger than MAX_BATCH_SIZE."""
  limit = BATCH_SIZE if size is None else _positive_int(size, BATCH_SIZE, MAX_BATCH_SIZE)
  batch = []
  for item in items:
    batch.append(item)
    if len(batch) >= limit:
      yield batch
      batch = []
  if batch:
    yield batch


def _read_response(req: urllib.request.Request, timeout: int, operation: str) -> bytes:
  """Read a response, classifying failures instead of relying on message parsing."""
  try:
    with urllib.request.urlopen(req, timeout=timeout) as resp:
      return resp.read()
  except urllib.error.HTTPError as e:
    detail = ""
    try:
      detail = e.read().decode("utf-8", errors="replace")[:1000]
    except Exception:
      pass
    transient = e.code == 429 or 500 <= e.code < 600
    raise ComfyRequestError(
        f"{operation}失败：HTTP {e.code} {e.reason}" + (f"；响应：{detail}" if detail else ""),
        status=e.code, transient=transient,
    ) from e
  except urllib.error.URLError as e:
    raise ComfyRequestError(
        f"{operation}失败：无法连接 ComfyUI（{e.reason}）", transient=True,
    ) from e
  except (OSError, http.client.HTTPException) as e:
    # A read timeout or connection reset happens in resp.read(), after urlopen
    # returned. Neither is a URLError/RuntimeError, so both used to bypass retries.
    raise ComfyRequestError(
        f"{operation}失败：读取响应中断（{e}）", transient=True,
    ) from e


def _get_json(
    url: str,
    timeout: int,
    operation: str,
    retries: int = GET_RETRIES,
    deadline: Optional[float] = None,
) -> dict:
  """GET JSON with bounded retries for transient network/server failures.

  `deadline` is an absolute ``time.monotonic()`` value: every read, backoff and
  retry stays inside it, and running out raises `ComfyDeadlineError` so callers
  can tell an overall wait timeout from a single transient read timeout.
  """
  delay = 1.0
  for attempt in range(retries + 1):
    if deadline is not None:
      remaining = deadline - time.monotonic()
      if remaining <= 0:
        raise ComfyDeadlineError(f"{operation}：已超过整体等待时限，请检查显存或后台日志。")
      timeout = max(0.001, min(timeout, remaining))
    req = urllib.request.Request(url, method="GET")
    try:
      raw = _read_response(req, timeout, operation)
      try:
        return json.loads(raw.decode("utf-8"))
      except (UnicodeDecodeError, json.JSONDecodeError) as e:
        raise ComfyRequestError(f"{operation}返回了无效 JSON：{e}", transient=False) from e
    except ComfyRequestError as e:
      if not e.transient or attempt >= retries:
        raise
      if deadline is None:
        time.sleep(delay)
      else:
        time.sleep(min(delay, max(0.0, deadline - time.monotonic())))
      delay = min(delay * 2, 8.0)
  raise ComfyRequestError(f"{operation}失败：重试耗尽", transient=True)  # pragma: no cover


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
  candidates = sorted(
      sub_root.rglob("project.json"),
      key=lambda f: f.stat().st_mtime,
      reverse=True,
  )
  if not candidates:
    raise FileNotFoundError(
        f"未在 {sub_root.relative_to(BASE_DIR)} 下找到任何 project.json！\n"
        f"请先建立目录（如 {hint_example}）后再运行。"
    )

  if len(candidates) == 1:
    return candidates[0].parent

  options = "\n".join(
      f"  {i}. {candidate.parent.relative_to(BASE_DIR)}"
      for i, candidate in enumerate(candidates, 1)
  )
  if not sys.stdin.isatty():
    raise RuntimeError(
        f"有多个工程，请传入 project.json 或目录后再运行：\n{options}"
    )

  try:
    raw = input(
        f"发现多个工程，选择要制作的序号（1-{len(candidates)}，n 取消）: "
    ).strip()
  except EOFError:
    raise RuntimeError(f"已取消选择。可选工程：\n{options}")

  if raw.lower() in ("n", "no", "q", "quit"):
    raise RuntimeError(f"已取消。可选工程：\n{options}")
  try:
    index = int(raw) - 1
  except ValueError:
    raise RuntimeError(f"无效选择：{raw!r}\n可选工程：\n{options}")
  if not 0 <= index < len(candidates):
    raise RuntimeError(f"序号超出范围：{raw}\n可选工程：\n{options}")
  return candidates[index].parent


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


def upload_audio(audio_path: Path) -> str:
  """Place a local audio file in ComfyUI's input dir; return its filename.

  ComfyUI's /upload/audio endpoint is not available on all builds (405 here),
  and LoadAudio only needs a filename in the input directory.
  """
  audio_path = Path(audio_path)
  if not audio_path.is_file():
    raise FileNotFoundError(f"待上传音频不存在：{audio_path}")
  input_dir = COMFY_OUTPUT_DIR.parent / "input"
  input_dir.mkdir(parents=True, exist_ok=True)
  dst = input_dir / audio_path.name
  shutil.copy2(audio_path, dst)
  return dst.name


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
      raise ComfyDeadlineError(
          f"ComfyUI 任务 {prompt_id} 超时（>{timeout_sec}s），请检查显存或后台日志。"
      )
    try:
      history = _get_json(
          f"{COMFY_URL}/history/{prompt_id}",
          # Never let a single read or its retries outlive the overall deadline.
          timeout=max(0.001, min(15, remaining)),
          operation=f"查询 ComfyUI 任务 {prompt_id}",
          deadline=deadline,
      )
    except ComfyRequestError as e:
      # Permanent failures (4xx, invalid JSON) must surface immediately.
      if not e.transient:
        raise
      if time.monotonic() + interval >= deadline:
        raise ComfyRequestError(
            f"查询任务 {prompt_id} 失败：{e}", status=e.status, transient=True,
        ) from e
      time.sleep(min(interval, max(0, deadline - time.monotonic())))
      interval = min(interval * 1.5, POLL_INTERVAL_MAX)
      continue

    if prompt_id in history:
      item = history[prompt_id]
      status = item.get("status", {})
      if status.get("status_str") == "error":
        msgs = status.get("messages", [])
        raise ComfyRequestError(f"ComfyUI 节点执行报错: {msgs}", transient=False)
      return item

    time.sleep(min(interval, max(0, deadline - time.monotonic())))
    interval = min(interval * 1.25, POLL_INTERVAL_MAX)


def set_output_prefix(wf: dict, prefix: str) -> None:
  """Give a workflow's save nodes a unique per-job output prefix.

  Without this, batched jobs writing to the same output directory can overwrite
  each other's files before the caller maps history outputs to shot files.
  """
  for _key, node in find_nodes(wf, "save"):
    inputs = node.get("inputs", {})
    if "filename_prefix" in inputs:
      inputs["filename_prefix"] = prefix


def queue_prompts(tasks: Iterable[tuple]) -> dict:
  """Submit many workflows, keyed by caller-supplied keys (e.g. shot ids).

  `tasks` is an iterable of ``(key, workflow)`` pairs. Results are keyed by the
  caller's key, never by submission order. A failed submission is recorded for
  that key only; other tasks still go through. POST /prompt is never retried.
  """
  submissions = {}
  for key, workflow in tasks:
    try:
      submissions[key] = {"prompt_id": queue_prompt(workflow), "error": None}
    except Exception as exc:
      submissions[key] = {"prompt_id": None, "error": str(exc)}
  return submissions


def wait_for_all(
    submissions: dict,
    *,
    timeout_sec: int = 1200,
    poll_interval: float = POLL_INTERVAL_INITIAL,
) -> dict:
  """Poll all submissions with one GET /history per round.

  Results are ``{key: {"status", "prompt_id", "error", "history"}}`` where
  status is ``success`` / ``failed``. The caller owns the ``prompt_id -> key``
  mapping and can map history outputs to per-shot destination files. When
  /history is truncated, use rate-limited /history/{prompt_id} lookups for
  missing IDs. Waiting never submits another workflow.
  """
  results = {}
  pending = {}
  owners = {}
  for key, info in submissions.items():
    prompt_id = info.get("prompt_id")
    if not prompt_id:
      results[key] = {
          "status": "failed", "prompt_id": None,
          "error": info.get("error") or "提交失败", "history": None,
      }
      continue
    pending[key] = prompt_id
    owners.setdefault(prompt_id, []).append(key)

  deadline = time.monotonic() + timeout_sec
  interval = max(0.001, float(poll_interval))
  url = f"{COMFY_URL}/history"
  if POLL_HISTORY_LIMIT:
    url += f"?max_last_history_items={POLL_HISTORY_LIMIT}"
  next_probe = {}

  while pending:
    remaining = deadline - time.monotonic()
    if remaining <= 0:
      for key, prompt_id in pending.items():
        results[key] = {
            "status": "failed", "prompt_id": prompt_id,
            "error": f"ComfyUI 任务 {prompt_id} 超时（>{timeout_sec}s）", "history": None,
        }
      break

    try:
      history = _get_json(
          url, timeout=max(0.001, min(15, remaining)),
          operation="批量查询 ComfyUI 任务历史",
          deadline=deadline,
      )
    except ComfyDeadlineError:
      # Deadline passed mid-retry: loop back so the remaining<=0 branch records every key.
      continue
    except ComfyRequestError as exc:
      if not exc.transient:
        raise
      if time.monotonic() + interval >= deadline:
        for key, prompt_id in pending.items():
          results[key] = {
              "status": "failed", "prompt_id": prompt_id,
              "error": f"批量查询任务历史失败：{exc}", "history": None,
          }
        break
      time.sleep(min(interval, max(0, deadline - time.monotonic())))
      interval = min(interval * 1.5, POLL_INTERVAL_MAX)
      continue

    if not isinstance(history, dict):
      history = {}
    # Keep the one-request fast path while batch history makes progress.
    # A busy server can return *other* jobs even if a pending job is already
    # complete. Probe missing IDs when stalled, explicitly limited, or on
    # the last poll. Throttle each distinct ID (aliases share a probe).
    pending_ids = dict.fromkeys(pending.values())
    last_poll = deadline - time.monotonic() <= interval
    if POLL_HISTORY_LIMIT or last_poll or not any(pid in history for pid in pending_ids):
      for prompt_id in pending_ids:
        now = time.monotonic()
        if now >= deadline:
          break
        if prompt_id in history or (not last_poll and now < next_probe.get(prompt_id, now)):
          continue
        next_probe[prompt_id] = now + POLL_INTERVAL_MAX
        try:
          single = _get_json(
              f"{COMFY_URL}/history/{prompt_id}",
              timeout=max(0.001, min(15, deadline - now)),
              operation=f"补查 ComfyUI 任务 {prompt_id}",
              retries=0,  # Opportunistic reads must not hold up other pending IDs.
              deadline=deadline,
          )
        except ComfyDeadlineError:
          break
        except ComfyRequestError:
          # Some builds don't expose single-ID history: bulk polling remains
          # authoritative for those servers, up to the same overall deadline.
          continue
        if isinstance(single, dict) and prompt_id in single:
          history[prompt_id] = single[prompt_id]

    for prompt_id in pending_ids:
      keys = owners[prompt_id]
      item = history.get(prompt_id)
      if item is None:
        continue
      state = item.get("status", {})
      if state.get("status_str") == "error":
        message = f"ComfyUI 节点执行报错: {state.get('messages', [])}"
        for key in keys:
          results[key] = {
              "status": "failed", "prompt_id": prompt_id,
              "error": message, "history": None,
          }
      else:
        for key in keys:
          results[key] = {
              "status": "success", "prompt_id": prompt_id,
              "error": None, "history": item,
          }
      for key in keys:
        pending.pop(key, None)

    if pending:
      time.sleep(min(interval, max(0, deadline - time.monotonic())))
      interval = min(interval * 1.25, POLL_INTERVAL_MAX)
  return results
