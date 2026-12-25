"""Explicit read scope shared only by a comic series' immediate audio folders."""
from __future__ import annotations

from contextlib import contextmanager
import hashlib
from pathlib import Path

from . import read_paths as paths


def series_root(project):
    root = paths.root_dir(Path(project))
    if root.parent.parent.name != "comic":
        raise paths.ReadBoundary("仅系列漫剧的单集可导入系列音频")
    return paths.root_dir(root.parent)


def series_relative(value):
    rel = paths.relative(value)
    if (not rel.startswith(("audio/", "assets/audio/"))
            or Path(rel).suffix.lower() not in (".wav", ".flac", ".mp3")
            or not paths._scope(rel, set())):
        raise paths.ReadBoundary("系列素材只允许 audio/ 或 assets/audio/ 内常规音频")
    return rel


@contextmanager
def open_series_media(project, relative, *, expected_sha256=None):
    parent, rel = series_root(project), series_relative(relative)
    with paths.open_media_file(parent, rel, set()) as pair:
        if pair[1].st_size > 128 << 20:
            raise paths.ReadBoundary("系列音频超过导入上限")
        yield pair


def source(project, path):
    digest = hashlib.sha256()
    rel = series_relative(path)
    with open_series_media(project, rel) as (handle, info):
        for chunk in iter(lambda:handle.read(1 << 20), b""):
            digest.update(chunk)
    return {"relpath":rel, "sha256":digest.hexdigest(), "size":info.st_size, "series":True}


def inventory(project):
    try:
        parent = series_root(project)
    except paths.ReadBoundary:
        return {"audio":[]}
    rows, inspected = [], 0
    todo = [("audio",0), ("assets/audio",0)]
    while todo and inspected < 2048 and len(rows) < 512:
        base, depth = todo.pop()
        try:
            folder,_ = paths.checked(parent, base, directory=True)
            paths.reject_nested(parent, base, directory=True)
            entries = paths.children(folder, limit=min(2048-inspected,512))
        except (OSError, ValueError):
            continue
        inspected += len(entries)
        for entry in entries:
            rel = entry.relative_to(parent).as_posix()
            try:
                if entry.is_dir() and depth < 5:
                    if paths.relative(rel) and not any(part.startswith((".", "_")) for part in rel.split("/")):
                        todo.append((rel,depth+1))
                    continue
                rel = series_relative(rel)
                with open_series_media(project, rel) as (_, info):
                    rows.append({"path":rel,"size":info.st_size,"kind":"audio"})
            except (OSError, ValueError):
                continue
    return {"audio":sorted(rows,key=lambda row:row["path"])[:512]}
