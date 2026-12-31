"""File-bound, observational short-film previews; never a production approval."""
from __future__ import annotations

from contextlib import contextmanager
from functools import lru_cache
import hashlib
import os
import re
from typing import BinaryIO, NamedTuple

from . import paths

RECORD = "output/delivery/short-preview.json"
LIMIT = 512 << 20
HASH = re.compile(r"[0-9a-f]{64}")


class VerifiedPreview(NamedTuple):
    """Only returned after hashing this open handle against the requested SHA."""
    handle: BinaryIO
    info: os.stat_result


def _digest(value):
    return isinstance(value, str) and HASH.fullmatch(value) is not None


def _number(value, minimum, maximum):
    return type(value) is int and minimum <= value <= maximum


def _manifest(root):
    paths.reject_nested(root, RECORD)
    data, manifest_sha = paths.document(root, RECORD, limit=64 << 10)
    project, revision = paths.document(root, "project.json")
    if (project.get("type") != "mv" and (project.get("production") or {}).get("kind") != "mv"):
        raise paths.ReadBoundary("Short preview requires an MV project")
    if (type(data.get("schema_version")) is not int or data["schema_version"] != 1
            or data.get("kind") != "short-film-preview"
            or data.get("project_sha256") != revision):
        raise paths.ReadBoundary("Short preview project revision mismatch")
    frames, fps, size = data["frames"], data["fps"], data["size"]
    if (not _number(fps, 1, 120) or not _number(frames, 1, fps * 120)
            or not isinstance(size, list) or len(size) != 2
            or not all(_number(n, 1, 8192) for n in size)):
        raise paths.ReadBoundary("Invalid short preview timing")
    members = {}

    def media(value, kind):
        name, digest = value["name"], value["sha256"]
        rel = "output/delivery/" + paths.relative(name)
        if (not paths.is_short_preview_media(rel) or paths.media_kind(rel) != kind
                or not _digest(digest) or rel.casefold() in members
                or not paths._scope(rel, {rel}, verified_delivery=True)):
            raise paths.ReadBoundary("Invalid short preview member")
        row = {"name":name, "path":rel, "sha256":digest, "kind":kind}
        members[rel.casefold()] = row
        return row

    video = media(data["video"], "video")
    covers = data.get("covers", [])
    if not isinstance(covers, list) or len(covers) > 4:
        raise paths.ReadBoundary("Invalid short preview covers")
    covers = [media(cover, "image") for cover in covers]
    audio = media(data["audio"], "audio") if "audio" in data else None
    shots = data["shots"]
    ids = [s["shot_id"] for s in project["shots"]]
    if (not isinstance(shots, list) or not 0 < len(shots) == len(ids) <= 12
            or not all(_number(sid, 1, 10000) for sid in ids) or len(set(ids)) != len(ids)):
        raise paths.ReadBoundary("Invalid short preview shot coverage")
    cursor, results = 0, []
    for row, sid in zip(shots, ids):
        start, end = row["start_frame"], row["end_frame"]
        if (not _number(row["shot_id"], 1, 10000) or row["shot_id"] != sid
                or not _number(start, 0, frames) or start != cursor
                or not _number(end, start + 1, frames)):
            raise paths.ReadBoundary("Invalid short preview shot intervals")
        results.append({"shot_id":sid, "start_frame":start, "end_frame":end,
                        "still":media(row["still"], "image"), "video":media(row["video"], "video")})
        cursor = end
    if cursor != frames:
        raise paths.ReadBoundary("Incomplete short preview frame coverage")
    return {"verified":True, "video":video, "audio":audio, "covers":covers, "shots":results,
            "frames":frames, "fps":fps, "size":size, "manifest_sha256":manifest_sha, "project_sha256":revision,
            "verification":"file_sha256_and_header_verified_not_formal"}, members


@contextmanager
def _open_member(root, row, limit):
    rel = row["path"]
    with paths.open_media_file(root, rel, {rel}, verified_delivery=True) as (handle, info):
        if info.st_size > limit:
            raise paths.ReadBoundary("Short preview exceeds read budget")
        digest = hashlib.sha256()
        remaining = info.st_size
        while remaining:
            block = handle.read(min(remaining, 1 << 20))
            if not block:
                raise paths.ReadBoundary("Short preview changed during read")
            digest.update(block)
            remaining -= len(block)
        if handle.read(1) or digest.hexdigest() != row["sha256"]:
            raise paths.ReadBoundary("Short preview file digest mismatch")
        handle.seek(0)
        yield handle, info


@lru_cache(maxsize=256)
def _verified_size(root, rel, digest, version, size):
    """Cache snapshot observations only. Media requests always hash their own handle."""
    with _open_member(root, {"path": rel, "sha256": digest}, size) as (_, info):
        if paths._version(info) != version:
            raise paths.ReadBoundary("Short preview changed before verification")
        return info.st_size


def preview_view(root):
    try:
        paths.checked(root, RECORD)
    except FileNotFoundError:
        return None, "none"
    except (OSError, ValueError):
        return None, "blocked"
    try:
        result, members = _manifest(root)
        budget = LIMIT
        for row in members.values():
            rel = row["path"]
            paths.reject_nested(root, rel)
            _, info = paths.checked(root, rel)
            if info.st_size > budget:
                raise paths.ReadBoundary("Short preview exceeds read budget")
            budget -= _verified_size(root, rel, row["sha256"], paths._version(info), info.st_size)
        if (paths.document(root, RECORD, limit=64 << 10)[1] != result["manifest_sha256"]
                or paths.document(root, "project.json")[1] != result["project_sha256"]):
            raise paths.ReadBoundary("Short preview manifest changed")
        return result, "verified"
    except (OSError, ValueError, TypeError, KeyError, AttributeError, IndexError, OverflowError):
        return None, "blocked"


@contextmanager
def open_preview_media(root, rel, expected_sha256):
    """Check the intact manifest and requested member only; full verification is for the snapshot."""
    try:
        result, members = _manifest(root)
        row = members.get(rel.casefold())
        if not row or row["path"] != rel or row["sha256"] != expected_sha256:
            raise paths.ReadBoundary("Short preview media not registered or SHA-256 mismatch")
        with _open_member(root, row, LIMIT) as opened:
            if (paths.document(root, RECORD, limit=64 << 10)[1] != result["manifest_sha256"]
                or paths.document(root, "project.json")[1] != result["project_sha256"]):
                raise paths.ReadBoundary("Short preview manifest changed")
            yield VerifiedPreview(*opened)
    except (OSError, ValueError, TypeError, KeyError, AttributeError, IndexError, OverflowError) as exc:
        raise paths.ReadBoundary("Short preview media evidence unavailable") from exc
