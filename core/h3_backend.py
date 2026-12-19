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
