"""Publish verified private outputs without importing a temporary Windows DACL."""
from __future__ import annotations

from contextlib import contextmanager
import hashlib
import os
from pathlib import Path
import stat
import uuid

from ai_studio.core.project.file_identity import matches_open_path, same_snapshot


def _info(path):
    info = path.lstat()
    if (stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & 0x400
            or not (stat.S_ISDIR(info.st_mode) or stat.S_ISREG(info.st_mode) and info.st_nlink == 1)):
        raise ValueError("Publication requires ordinary directories and single-link files")
    return info


def _identity(path):
    info = _info(path)
    return info.st_dev, info.st_ino


def _digest(path):
    sha = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1 << 20), b""):
            sha.update(block)
    return sha.hexdigest()


def _copy(source, target, created, expected=None):
    before = _info(source)
    sha = hashlib.sha256()
    with source.open("rb") as src, target.open("xb") as dst:
        created.append((target, _identity(target)))
        if not matches_open_path(before, os.fstat(src.fileno())):
            raise ValueError("Publication source changed while opening")
        for block in iter(lambda: src.read(1 << 20), b""):
            sha.update(block)
            dst.write(block)
        dst.flush()
        os.fsync(dst.fileno())
    if (not same_snapshot(before, _info(source)) or expected is not None and sha.hexdigest() != expected
            or _digest(target) != sha.hexdigest()):
        raise ValueError("Publication digest mismatch")


@contextmanager
def _stage(destination):
    parent = destination.parent
    identity = _identity(parent)
    if os.path.lexists(destination):
        raise FileExistsError(str(destination))
    # Python 3.13 uses a protected DACL for mkdtemp/0700 on Windows.
    # Create ordinary siblings instead. Do not copy ACLs, modes or timestamps.
    stage = parent / (".stage-" + uuid.uuid4().hex)
    created = []

    try:
        yield stage, created
        if _identity(parent) != identity or any(_identity(f) != ident for f, ident in created):
            raise ValueError("Publication staging path changed")
        # On Windows rename is atomic and fails if the destination exists.
        stage.rename(destination)
        created.clear()
    finally:
        for path, ident in reversed(created):
            try:
                if _identity(parent) == identity and _identity(path) == ident:
                    path.rmdir() if path.is_dir() else path.unlink()
            except (OSError, ValueError):
                pass


def publish_file(source: Path, destination: Path, digest: str, *, guard=None):
    if os.name != "nt" or source.parent == destination.parent:
        if guard:
            guard()
        os.link(source, destination)
        return
    with _stage(destination) as (stage, created):
        _copy(source, stage, created, digest)
        version = _info(stage)
        if guard:
            guard()
        if not same_snapshot(version, _info(stage)):
            raise ValueError("Staged media changed before publication")


def publish_tree(source: Path, destination: Path, *, guard=None):
    if os.name != "nt":
        if guard:
            guard()
        source.rename(destination)
        return
    with _stage(destination) as (stage, created):
        def copy_tree(folder, target):
            before = _info(folder)
            target.mkdir(mode=0o755)
            created.append((target, _identity(target)))
            for path in folder.iterdir():
                output = target / path.name
                if stat.S_ISDIR(_info(path).st_mode):
                    copy_tree(path, output)
                else:
                    _copy(path, output, created)
            if not same_snapshot(before, _info(folder)):
                raise ValueError("Publication bundle changed during copy")

        copy_tree(source, stage)
        versions = [(path, _info(path)) for path, _ in created]
        if guard:
            guard()
        if any(not same_snapshot(before, _info(path)) for path, before in versions):
            raise ValueError("Staged bundle changed before publication")
