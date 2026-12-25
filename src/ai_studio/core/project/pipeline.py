"""Shared pipeline primitives for the MV and comic entry points."""
from __future__ import annotations

import logging
import os
import shutil
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Callable, Iterable, Iterator, Optional, Sequence

from .schema import validate_project

LOG = logging.getLogger(__name__)


@contextmanager
def temporary_work_dir(path: Path, *, preserve_on_error: bool = True) -> Iterator[Path]:
  """Create a unique per-run scratch directory under `path` and clean it on success.

  `path` is only the scratch root; the yielded directory is newly created for
  this run, so nothing pre-existing (user material, older intermediates) is ever
  removed. On failure scratch data is preserved by default to aid diagnosis; set
  preserve_on_error=False when all intermediate files are reproducible.
  """
  root = Path(path)
  root.mkdir(parents=True, exist_ok=True)
  scratch = root / f"_run_{time.time_ns()}_{os.getpid()}"
  scratch.mkdir(parents=True, exist_ok=False)
  try:
    yield scratch
  except BaseException:
    if not preserve_on_error:
      shutil.rmtree(scratch, ignore_errors=True)
    raise
  else:
    shutil.rmtree(scratch, ignore_errors=True)


def stage_banner(stages: Sequence[str], name: str, text: str = "") -> str:
  """Build a numbered stage banner from the single declarative stage table.

  Callers pass the same stage names they hand to ``run_pipeline``, so the
  printed ``x/N`` can never drift from the stages actually executed.
  """
  names = list(stages)
  if name not in names:
    raise ValueError(f"阶段 {name!r} 不在阶段表中：{names}")
  index = names.index(name) + 1
  return f"\n================ [阶段 {index}/{len(names)}] {text or name} ================"


def run_pipeline(
    project: dict,
    steps: Iterable[tuple[str, Callable]],
    source: str = "project.json",
    state: Optional[dict] = None,
    video_mode: str | None = None,
    production_kind: str | None = None,
) -> dict:
  """Validate once, run named pipeline stages in order, and return shared state.

  Each callback receives ``(validated_project, state)``. Domain stages exchange
  intermediate values (e.g. audio and durations) through ``state`` instead of
  forcing the two pipelines to share domain-specific functions.
  """
  validated = validate_project(project, source, video_mode=video_mode, production_kind=production_kind)
  shared = {} if state is None else state
  shared.setdefault("status", {})
  shared.setdefault("errors", [])
  for name, callback in steps:
    LOG.info("Pipeline stage started: %s", name)
    try:
      callback(validated, shared)
    except Exception as exc:
      from ai_studio.core.review.quality import QualityPending
      if isinstance(exc, QualityPending):
        shared["status"][name] = "waiting_review"
        raise
      shared["status"][name] = "failed"
      shared["errors"].append(f"{name}: {exc}")
      raise
    shared["status"].setdefault(name, "success")
    failed = [key for key, value in shared["status"].items() if value == "failed"]
    if failed:
      raise RuntimeError(f"阶段 {name} 存在失败项，停止后续阶段：{', '.join(failed)}")
    LOG.info("Pipeline stage completed: %s", name)
  return shared


def has_failures(state: dict) -> bool:
  """True when any recorded stage/shot outcome failed."""
  return any(v == "failed" for v in (state.get("status") or {}).values()) or bool(state.get("errors"))


def print_status_summary(state: dict) -> None:
  """Print per-stage/per-shot outcomes recorded in the shared pipeline state."""
  status = state.get("status") or {}
  errors = state.get("errors") or []
  if not status and not errors:
    return
  print("\n===== 执行结果汇总 =====")
  for name, outcome in status.items():
    print(f"  {name}: {outcome}")
  for error in errors:
    print(f"  [失败] {error}")
