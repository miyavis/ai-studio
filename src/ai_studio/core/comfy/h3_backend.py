"""Shared H3 backend selection for comic and music-video pipelines."""
from __future__ import annotations


def select_h3_backend(project: dict | None = None,
                      settings: dict | None = None) -> tuple[str, str]:
  project = project or {}
  settings = settings or {}
  value = str(
      project.get("h3_backend")
      or settings.get("h3_backend")
      or "pika_h3_ref2va"
  ).strip().lower().replace("-", "_")
  if value in ("pika", "pika_ref2va", "pika_h3_ref2va"):
    return "pika_h3_ref2va", "pika_ref2va"
  if value in ("pi_h3", "pi_h3_fl2va", "fl2va"):
    return "pi_h3_fl2va", "fl2va"
  raise ValueError(
      f"不支持的 h3_backend={value!r}；请使用 pika_h3_ref2va 或 pi_h3_fl2va"
  )


def select_mv_backend(project, settings=None) -> tuple[str, str]:
  """Old pi-H3 MVs use I2V. An explicit project flag opts into endpoint control."""
  if project is None:
    project = {}
  shots = project.get("shots")
  if shots is not None and not isinstance(shots, (list, tuple)):
    raise ValueError("shots must be a list")
  if any(isinstance(s, dict) and "mv_frame_mode" in s for s in (shots or [])):
    raise ValueError("mv_frame_mode 是项目级字段，请放到 project.json 顶层")
  if project.get("mv_frame_mode") is None:
    backend, mode = select_h3_backend(project, settings)
    return backend, "i2va" if mode == "fl2va" else mode
  if project["mv_frame_mode"] != "fl2va":
    raise ValueError("mv_frame_mode 只支持显式 fl2va；省略该字段沿用原后端")
  if project.get("h3_backend") is not None and select_h3_backend(project)[1] != "fl2va":
    raise ValueError("mv_frame_mode=fl2va 与显式 h3_backend 冲突；需要 pi_h3_fl2va")
  return "pi_h3_fl2va", "fl2va"
