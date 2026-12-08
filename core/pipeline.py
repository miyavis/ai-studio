"""Shared pipeline primitives for the MV and comic entry points."""
from __future__ import annotations

import logging
import shutil
from contextlib import contextmanager
from pathlib import Path
from typing import Callable, Iterable, Iterator

from .project import validate_project

LOG = logging.getLogger(__name__)


@contextmanager
def temporary_work_dir(path: Path, *, preserve_on_error: bool = True) -> Iterator[Path]:
  """Create a per-run scratch directory and clean it on success.

  On failure scratch data is preserved by default to aid diagnosis. Set
  preserve_on_error=False when all intermediate files are reproducible.
  """
  path = Path(path)
  path.mkdir(parents=True, exist_ok=True)
  try:
    yield path
  except BaseException:
    if not preserve_on_error:
      shutil.rmtree(path, ignore_errors=True)
    raise
  else:
    shutil.rmtree(path, ignore_errors=True)


def run_pipeline(project: dict, steps: Iterable[tuple[str, Callable]], source: str = "project.json") -> dict:
  """Validate once, run named pipeline stages in order, and log boundaries.

  Each callback receives the validated project mapping. This keeps orchestration
  consistent without forcing the two pipelines to share domain-specific stages.
  """
  validated = validate_project(project, source)
  for name, callback in steps:
    LOG.info("Pipeline stage started: %s", name)
    callback(validated)
    LOG.info("Pipeline stage completed: %s", name)
  return validated
