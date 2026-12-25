"""Paths anchored to the source checkout, not the caller working directory."""
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
