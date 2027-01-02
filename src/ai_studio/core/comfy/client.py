from contextlib import contextmanager
from contextvars import ContextVar
import http.client
import json
import os
import re
import time
from threading import Lock
import urllib.error
import urllib.request
from pathlib import Path
from ai_studio.paths import REPO_ROOT
from typing import Optional


BASE_DIR = REPO_ROOT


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


# These are explicitly selected settings; never infer output from the Python
# interpreter used by AI Studio. Actual server discovery happens lazily.
_DEFAULT_URL = "http://127.0.0.1:8188"
_EXPLICIT_URL = os.environ.get("COMFY_URL") or CFG.get("comfy_url")
COMFY_URL = (_EXPLICIT_URL or _DEFAULT_URL).rstrip("/")
_endpoint_selected = False
_endpoint_lock = Lock()
_scoped_transport = ContextVar("ai_studio_comfy_transport", default=None)


@contextmanager
def scoped_transport(base_url, read_response):
  """Opt in to a caller-managed local transport without changing other callers."""
  from .environment import loopback
  if not isinstance(base_url, str) or not loopback(base_url) or not callable(read_response):
    raise ValueError("Scoped ComfyUI transport requires an explicit loopback endpoint")
  token = _scoped_transport.set((base_url.rstrip("/"), read_response))
  try:
    yield
  finally:
    _scoped_transport.reset(token)


def endpoint():
  """Bind a single endpoint for this process before any upload or submission."""
  scoped = _scoped_transport.get()
  if scoped is not None:
    return scoped[0]
  with _endpoint_lock:
    return _process_endpoint()


def _process_endpoint():
  global COMFY_URL, _endpoint_selected
  if _EXPLICIT_URL or COMFY_URL != _DEFAULT_URL or _endpoint_selected:
    return COMFY_URL
  if os.name == "nt":
    from .environment import choose_local_endpoint, windows_comfy_ports
    COMFY_URL = choose_local_endpoint(windows_comfy_ports(),
        lambda url: _get_json(url + "/system_stats", timeout=1.5, operation="检测 ComfyUI", retries=0))
  _endpoint_selected = True
  return COMFY_URL

_output_setting = os.environ.get("COMFY_OUTPUT") or CFG.get("comfy_output")
COMFY_OUTPUT_DIR = Path(_output_setting).expanduser() if _output_setting else BASE_DIR


def system_stats():
  from .environment import loopback
  chosen = endpoint()
  if not loopback(chosen):
    raise ValueError("自动检测仅支持已选定的本机 ComfyUI；远程服务请显式配置")
  try:
    return _get_json(chosen + "/system_stats", timeout=5, operation="检测 ComfyUI 服务", retries=0)
  except (ComfyRequestError, ComfyDeadlineError) as exc:
    raise ValueError(f"无法检测 ComfyUI 实例：{exc}") from exc


def runtime_layout(stats=None):
  from .environment import loopback, resolve_layout, windows_listening_python
  chosen = endpoint()
  if not loopback(chosen):
    raise ValueError("路径自动检测仅支持已选定的本机 ComfyUI；远程服务请显式配置 comfy_output/comfy_input")
  config = dict(CFG)
  if not config.get("comfy_root") and os.environ.get("COMFYUI_ROOT"):
    config["comfy_root"] = os.environ["COMFYUI_ROOT"]
  return resolve_layout(config, os.environ, system_stats() if stats is None else stats,
                        windows_listening_python(chosen))


def output_dir() -> Path:
  # Keep explicit local/shared mapping support. The repo sentinel is never a
  # real Comfy output path, even if a stale artifact with a matching name exists.
  selected = Path(COMFY_OUTPUT_DIR)
  if selected != BASE_DIR:
    if not selected.is_absolute() or not selected.is_dir():
      raise ValueError("config.json comfy_output 必须是实际存在的绝对目录")
    result = selected.resolve()
    # Real configured paths on loopback must agree with active reported paths;
    # test/adaptor-injected mappings and explicit remote mounts keep their contract.
    if _output_setting and selected == Path(_output_setting).expanduser():
      from .environment import loopback
      if loopback(endpoint()):
        result = runtime_layout().output_dir
  else:
    result = runtime_layout().output_dir
  if not result or result == BASE_DIR.resolve():
    raise ValueError("无法确定实际 ComfyUI 输出目录，请设置 comfy_root 或 comfy_output")
  return result


def input_dir() -> Path:
  from .environment import _absolute, loopback
  explicit = os.environ.get("COMFY_INPUT") or CFG.get("comfy_input")
  if explicit:
    if loopback(endpoint()):
      result = runtime_layout().input_dir
      if result is None:
        raise ValueError("无法确定实际 ComfyUI 输入目录")
      return result
    return _absolute(explicit, "comfy_input")
  if not loopback(endpoint()):
    raise ValueError("远程 ComfyUI 的本地输入映射需显式设置 comfy_input")
  result = runtime_layout().input_dir
  if not result:
    raise ValueError("无法确定实际 ComfyUI 输入目录，请设置 comfy_input")
  return result


def object_info() -> dict:
  caps = _get_json(endpoint() + "/object_info", timeout=10, operation="ComfyUI 节点/模型预检", retries=0)
  if not isinstance(caps, dict) or not caps:
    raise ValueError("ComfyUI /object_info 返回无效节点表")
  return caps


def preflight_graph(wf: dict) -> dict:
  from .environment import inspect_graph
  report = inspect_graph(wf, object_info())
  if report["status"] == "blocked":
    reasons = [f"缺节点 {name}" for name in report["missing_nodes"]]
    reasons.extend(f"缺模型/选项 {row['node']}.{row['field']}={row['value']}" for row in report["missing_models"])
    raise ValueError("ComfyUI 预检失败：" + "；".join(reasons))
  require_h3_attention(wf)
  return report


_H3_SAGE_NODE = "MiniMaxH3MemoryEfficientSageAttentionPatch"
_H3_SAGE_ERROR = ("sageattention is not new enough version or could not determine CUDA architecture, "
                  "cannot apply MiniMax H3 Memory Efficient Sage Attention Patch.")
_H3_HISTORY_LIMIT = 64


class ComfyRuntimeDependencyError(ValueError):
  """Local runtime preflight stopped before dispatch."""
  def __init__(self, status, hint):
    super().__init__(hint)
    self.code = "h3_sage_" + status


def _saved_sage_video(graph, sage_nodes, outputs):
  if not isinstance(outputs, dict):
    return False
  todo = [key for key, node in graph.items() if isinstance(node, dict) and node.get("class_type") == "SaveVideo"
          and isinstance(outputs.get(key), dict) and outputs[key].get("images")]
  visited = set()
  while todo:
    key = todo.pop()
    if key in sage_nodes:
      return True
    if key in visited:
      continue
    visited.add(key)
    node = graph.get(key)
    fields = node.get("inputs") if isinstance(node, dict) else None
    if isinstance(fields, dict):
      todo.extend(link[0] for link in fields.values() if isinstance(link, list) and len(link) == 2
                  and isinstance(link[0], str) and link[0] in graph and type(link[1]) is int)
  return False


def _h3_sage_history_status(history):
  if not isinstance(history, dict) or len(history) > _H3_HISTORY_LIMIT:
    return "unknown"
  failure = success = 0
  for job, item in history.items():
    if not isinstance(item, dict):
      continue
    prompt, status = item.get("prompt"), item.get("status")
    if (not isinstance(prompt, list) or len(prompt) < 3 or prompt[1] != job
        or not isinstance(prompt[2], dict) or not isinstance(status, dict)):
      continue
    nodes = {key for key, node in prompt[2].items()
             if isinstance(node, dict) and node.get("class_type") == _H3_SAGE_NODE}
    messages = status.get("messages")
    if not nodes or not isinstance(messages, list):
      continue
    for row in messages:
      if not isinstance(row, list) or len(row) != 2 or not isinstance(row[1], dict):
        continue
      tag, event = row
      stamp = event.get("timestamp")
      if event.get("prompt_id") != job or type(stamp) is not int or stamp <= 0:
        continue
      if (tag == "execution_success" and status.get("status_str") == "success" and status.get("completed") is True
          and _saved_sage_video(prompt[2], nodes, item.get("outputs"))):
        success = max(success, stamp)
      elif (tag == "execution_error" and status.get("status_str") == "error" and status.get("completed") is False
            and event.get("node_type") == _H3_SAGE_NODE and isinstance(event.get("node_id"), str)
            and event["node_id"] in nodes and event.get("exception_type") == "RuntimeError"
            and isinstance(event.get("exception_message"), str) and event["exception_message"].strip() == _H3_SAGE_ERROR):
        failure = max(failure, stamp)
  if failure > success:
    return "observed_failed"
  return "observed_success" if success > failure else "unknown"


def _h3_sage_runtime_status():
  # ComfyUI retains this history in memory. A restarted service, an evicted
  # receipt or an unknown launch environment isn't proof of a missing package.
  from .environment import loopback
  base = endpoint()
  if not loopback(base):
    return "unknown"
  try:
    req = urllib.request.Request(f"{base}/history?max_items={_H3_HISTORY_LIMIT}", method="GET")
    raw = _read_response(req, 3, "检查本机 H3 SageAttention 原作业状态", max_bytes=4 << 20)
    return _h3_sage_history_status(json.loads(raw))
  except (ValueError, RuntimeError, OSError):
    return "unknown"


def inspect_h3_attention(wf, *, probe=None):
  """Only the KJ MiniMax H3 Sage patch needs this extra read-only check."""
  if not any(isinstance(node, dict) and node.get("class_type") == _H3_SAGE_NODE for node in wf.values()):
    return None
  status = (probe or _h3_sage_runtime_status)()
  hints = {
      "observed_failed": "已选本机 ComfyUI 的原作业证实 H3 SageAttention 节点初始化失败；未提交新作业。"
                         "适用的竖屏 Pika 静音/画外旁白镜头可在审批前显式选已验证的 lowvram-8；"
                         "冻结计划须重新审查，口型或其他路线不可盲切。",
      "observed_success": "当前实例有实际通过 SageAttention 节点出片的记录，不保证其他图或 GPU 配置。",
      "unknown": "所选 ComfyUI 的 SageAttention 尚无成功出片证据；自动 Runner 不提交。"
                 "适用的竖屏 Pika 静音/画外旁白优先显式选已验证的 lowvram-8；"
                 "其他路线只在明确授权后显式验证一次，不以节点注册代替验证。",
  }
  return {"node": _H3_SAGE_NODE, "status": status, "hint": hints[status]}


def require_h3_attention(wf, *, require_observed_success=False):
  dependency = inspect_h3_attention(wf)
  if dependency is not None:
    status = dependency["status"]
    if status == "observed_failed" or (require_observed_success and status != "observed_success"):
      raise ComfyRuntimeDependencyError(status, dependency["hint"])


FPS = int(CFG.get("fps") or 24)
REFINE_CFG = CFG.get("refine") or {}

# Retry only safe GET requests. Retrying prompt submission could enqueue duplicate GPU jobs.
GET_RETRIES = 3
POLL_INTERVAL_INITIAL = 2.0
POLL_INTERVAL_MAX = 8.0




def _read_response(req: urllib.request.Request, timeout: int, operation: str, *, max_bytes=None) -> bytes:
  """Read a response, classifying failures instead of relying on message parsing."""
  def bounded(raw):
    if max_bytes is not None and len(raw) > max_bytes:
      raise ComfyRequestError(f"{operation}响应超出读取限制")
    return raw

  scoped = _scoped_transport.get()
  if scoped is not None:
    return bounded(scoped[1](req, timeout, operation))
  try:
    with urllib.request.urlopen(req, timeout=timeout) as resp:
      return bounded(resp.read() if max_bytes is None else resp.read(max_bytes + 1))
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
      raw = _read_response(req, timeout, operation, max_bytes=64 << 20)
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


def upload_image(img_path: Path) -> str:
  if not img_path.is_file():
    raise FileNotFoundError(f"待上传图片不存在：{img_path}")
  filename = re.sub(r'[\x00-\x1f"\\\x7f]', lambda m: f"%{ord(m[0]):02X}", img_path.name)
  boundary = "----ComfyUIBoundary" + os.urandom(16).hex()
  data = [
      f"--{boundary}\r\n".encode(),
      (
          'Content-Disposition: form-data; name="image";'
          f' filename="{filename}"\r\n'
      ).encode("utf-8"),
      b"Content-Type: application/octet-stream\r\n\r\n",
      img_path.read_bytes(),
      f"\r\n--{boundary}--\r\n".encode(),
  ]
  req = urllib.request.Request(
      f"{endpoint()}/upload/image",
      data=b"".join(data),
      headers={"Content-Type": f"multipart/form-data; boundary={boundary}"},
  )
  raw = _read_response(req, 30, f"上传图片 {img_path.name}", max_bytes=1 << 20)
  try:
    return json.loads(raw.decode("utf-8"))["name"]
  except (UnicodeDecodeError, json.JSONDecodeError, TypeError, KeyError) as e:
    raise RuntimeError(f"上传图片 {img_path.name} 后，ComfyUI 返回内容无效") from e


def queue_prompt(wf: dict, *, preflight=True) -> str:
  if preflight:
    preflight_graph(wf)
    output_dir()  # before POST: do not spend GPU on an inaccessible local result
  data = json.dumps({"prompt": wf}).encode("utf-8")
  req = urllib.request.Request(
      f"{endpoint()}/prompt", data=data, headers={"Content-Type": "application/json"}
  )
  raw = _read_response(req, 30, "提交 ComfyUI 工作流", max_bytes=1 << 20)
  try:
    return json.loads(raw.decode("utf-8"))["prompt_id"]
  except (UnicodeDecodeError, json.JSONDecodeError, TypeError, KeyError) as e:
    raise RuntimeError("提交工作流后，ComfyUI 未返回有效 prompt_id") from e


def wait_for_completion(prompt_id: str, timeout_sec: int = 1200) -> dict:
  """Poll task history with bounded transient-error retries and adaptive intervals."""
  from .environment import loopback
  deadline = time.monotonic() + timeout_sec
  interval = POLL_INTERVAL_INITIAL
  while True:
    remaining = deadline - time.monotonic()
    if remaining <= 0:
      raise ComfyDeadlineError(
          f"ComfyUI 任务 {prompt_id} 超时（>{timeout_sec}s），请检查显存或后台日志。"
      )
    try:
      base = endpoint()
      history = _get_json(
          f"{base}/history/{prompt_id}",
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

    if not isinstance(history, dict):
      raise ComfyRequestError("ComfyUI history must be an object")
    if prompt_id in history:
      item = history[prompt_id]
      if not isinstance(item, dict) or not isinstance(item.get("status", {}), dict):
        raise ComfyRequestError("Invalid ComfyUI history entry or status")
      status = item.get("status", {})
      if status.get("status_str") == "error":
        msgs = status.get("messages", [])
        raise ComfyRequestError(f"ComfyUI 节点执行报错: {msgs}", transient=False)
      return item

    # Keep a single local job responsive between shots. Failed GETs still back off.
    local = loopback(base)
    if local:
      interval = POLL_INTERVAL_INITIAL
    time.sleep(min(interval, max(0, deadline - time.monotonic())))
    if not local:
      interval = min(interval * 1.25, POLL_INTERVAL_MAX)
