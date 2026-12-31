"""Path, size and media allowlists at the local workbench boundary."""

from __future__ import annotations

from contextlib import ExitStack, contextmanager
from contextvars import ContextVar
from itertools import islice
import hashlib
import json
import math
import os
from pathlib import Path, PureWindowsPath
import re
import stat

from ai_studio.core.project.file_identity import matches_open_path, same_snapshot

JSON_LIMIT = 8 << 20
MEDIA_LIMIT = 4 << 30
CANDIDATE_LIMIT = 512 << 20
_MAX_ENTRIES = 12000
_REPARSE = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)
_RESERVED = re.compile(r"(?:CON|PRN|AUX|NUL|COM[0-9¹²³]|LPT[0-9¹²³])(?:\..*)?\Z", re.I)
_INVALID_PART = re.compile(r'[<>:"|?*\\\x00-\x1f\x7f]')
_SENSITIVE = re.compile(r"(?:^|[ ._-])(?:api[_-]?key|credentials?|secrets?|passwords?|private[_-]?key|id[_-]?(?:rsa|dsa|ecdsa|ed25519)|authorized[_-]?keys|tokens?)(?:[ ._-]|$)", re.I)

_MEDIA_TYPES = {
    ".png": "image", ".jpg": "image", ".jpeg": "image", ".webp": "image", ".gif": "image",
    ".mp4": "video", ".mkv": "video", ".mov": "video", ".webm": "video",
    ".wav": "audio", ".flac": "audio", ".mp3": "audio", ".m4a": "audio",
    ".ogg": "audio", ".opus": "audio", ".aac": "audio",
}
_MEDIA_DIRS = {
    "assets", "audio", "images", "input", "keyframes", "materials", "media", "reference",
    "references", "refs", "素材", "音频", "参考图",
}
_OUTPUT_DIRS = {
    ("output", "soundtrack", "assets"), ("output", "soundtrack", "mixes"),
    ("output", "tts"), ("output", "storyboard", "assets"),
    ("output", "review", "storyboards"), ("output", "review", "quality"),
    ("output", "asset_tasks"), ("output", "production", "candidates"),
    ("output", "production", "finishes"), ("output", "previs"), ("output", "director"),
}
_AUTHOR_PATH_KEYS = {
    "path", "file", "source_file", "reference_image", "reference_file", "reference_path",
    "manifest_path", "audio_path", "image_path", "video_path", "mask_path", "source_image",
    "source_path", "ref_image", "reference", "references", "bgm_path", "control_image",
    "character_ref_image", "visual_ref_image", "audio_file", "image_file", "video_file",
}


class ReadBoundary(ValueError):
    """Input is unsafe, invalid, changed while reading, or exceeds the workbench limit."""


def relative(value: str, *, authored: bool = False) -> str:
    if type(value) is not str or not 0 < len(value) <= 1000:
        raise ReadBoundary("需要工程内相对路径")
    value = value.replace("\\", "/") if authored else value
    parts = value.split("/")
    if PureWindowsPath(value).anchor or len(parts) > 24 or any(
        part in ("", ".", "..") or part != part.strip().rstrip(".")
        or len(part) > 255 or _RESERVED.fullmatch(part)
        or _INVALID_PART.search(part)
        for part in parts
    ):
        raise ReadBoundary("路径必须是规范的工程内相对路径")
    return "/".join(parts)


def _info(path: Path, *, directory: bool) -> os.stat_result:
    info = path.lstat()
    if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & _REPARSE:
        raise ReadBoundary("不接受符号链接、联接或重解析点")
    if directory:
        if not stat.S_ISDIR(info.st_mode):
            raise ReadBoundary("路径不是常规目录")
    elif not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
        raise ReadBoundary("路径不是单链接的常规文件")
    return info


def root_dir(directory: Path) -> Path:
    path = Path(directory).absolute()
    if ".." in path.parts:
        raise ReadBoundary("工程路径不可包含上级路由")
    for part in [*reversed(path.parents), path]:
        _info(part, directory=True)
    return path


def checked(root: Path, rel: str, *, directory=False) -> tuple[Path, os.stat_result]:
    parts = relative(rel).split("/")
    path = root
    for i, part in enumerate(parts, 1):
        path = path / part
        info = _info(path, directory=directory or i < len(parts))
    return path, info


def reject_nested(root, rel, *, directory=False, cache=None):
    """Reject project boundaries along an existing ancestor chain, without creating files."""
    parts = relative(rel).split("/")
    folder = root
    for part in parts if directory else parts[:-1]:
        folder /= part
        if cache is not None and folder in cache:
            continue
        try:
            _info(folder, directory=True)
        except FileNotFoundError:
            return
        try:
            (folder / "project.json").lstat()
        except FileNotFoundError:
            if cache is not None:
                cache.add(folder)
        else:
            raise ReadBoundary("路径属于另一个嵌套工程")


def _version(info):
    return (info.st_dev, info.st_ino, info.st_mode, info.st_nlink, info.st_size,
            info.st_mtime_ns, info.st_ctime_ns)


@contextmanager
def stream(root: Path, rel: str, *, limit: int):
    """Open via no-follow directory handles where supported; pin the verified inode."""
    path, before = checked(root, rel)
    if not 0 < before.st_size <= limit:
        raise ReadBoundary("文件为空或超过读取上限")
    with ExitStack() as stack:
        if os.open in os.supports_dir_fd and hasattr(os, "O_NOFOLLOW"):
            close = lambda fd: stack.callback(os.close, fd)
            flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
            current = os.open(root.anchor, flags)
            close(current)
            parts = root.parts[1:] + tuple(relative(rel).split("/"))
            for part in parts[:-1]:
                current = os.open(part, flags, dir_fd=current)
                close(current)
            fd = os.open(parts[-1], os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=current)
            try:
                handle = stack.enter_context(os.fdopen(fd, "rb"))
            except BaseException:
                os.close(fd)
                raise
        else:
            handle = stack.enter_context(path.open("rb"))
        opened = os.fstat(handle.fileno())
        if not matches_open_path(before, opened) or not same_snapshot(before, checked(root, rel)[1]):
            raise ReadBoundary("文件在打开期间发生变化")
        yield handle, before
        if (not same_snapshot(opened, os.fstat(handle.fileno()))
                or not same_snapshot(before, checked(root, rel)[1])):
            raise ReadBoundary("文件在读取期间发生变化")


def _unique(pairs):
    obj = {}
    for key, value in pairs:
        if key in obj:
            raise ReadBoundary("JSON 有重复字段")
        obj[key] = value
    return obj


def _bad_constant(_value):
    raise ReadBoundary("JSON 不允许非有限数值")


def _float(value):
    number = float(value)
    if not math.isfinite(number):
        raise ReadBoundary("JSON 不允许非有限数值")
    return number


def _validate_json(data):
    pending = [(data, 0)]
    visited = 0
    while pending:
        value, depth = pending.pop()
        visited += 1
        if depth > 48 or visited + len(pending) > 180000:
            raise ReadBoundary("JSON 过深或过于复杂")
        if isinstance(value, str) and re.search(r"[\ud800-\udfff]", value):
            raise ReadBoundary("JSON 含无效 Unicode")
        if isinstance(value, dict):
            pending.extend((part, depth + 1) for pair in value.items() for part in pair)
        if isinstance(value, list):
            pending.extend((part, depth + 1) for part in value)


def document(root: Path, rel: str, *, limit: int = JSON_LIMIT):
    with stream(root, rel, limit=limit) as (handle, info):
        raw = handle.read(info.st_size + 1)
        if len(raw) != info.st_size:
            raise ReadBoundary("JSON 文件在读取期间发生变化")
    try:
        obj = json.loads(raw.decode("utf-8-sig"), object_pairs_hook=_unique,
                         parse_constant=_bad_constant, parse_float=_float)
    except (UnicodeError, RecursionError, ValueError) as exc:
        raise ReadBoundary("无效的 JSON 文档") from exc
    _validate_json(obj)
    if not isinstance(obj, dict):
        raise ReadBoundary("JSON 文档必须为对象")
    return obj, hashlib.sha256(raw).hexdigest()


_snapshot_digests = ContextVar("workbench_snapshot_digests", default=None)


@contextmanager
def snapshot_digests():
    """Share digests only inside one viewer request, never across media opens."""
    token = _snapshot_digests.set({})
    try:
        yield
    finally:
        _snapshot_digests.reset(token)


def file_digest(root, relative_path, *, limit=CANDIDATE_LIMIT):
    cache = _snapshot_digests.get()
    if cache is not None:
        info = checked(root, relative_path)[1]
        if not 0 < info.st_size <= limit:
            raise ReadBoundary("文件为空或超过读取上限")
        key = (root, relative_path, _version(info))
        if key in cache:
            return cache[key]
    digest = hashlib.sha256()
    with stream(root, relative_path, limit=limit) as (handle, opened):
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    if cache is not None:
        cache[(root, relative_path, _version(opened))] = digest.hexdigest()
    return digest.hexdigest()


def author_paths(data):
    """Only authored file-reference fields can opt new locations into inventory."""
    pending = [(data, "")]
    while pending:
        value, key = pending.pop()
        if isinstance(value, dict):
            pending.extend(
                (child, name.casefold()) for name, child in value.items()
                if not _SENSITIVE.search(name)
            )
        elif isinstance(value, list):
            pending.extend((child, key) for child in value)
        elif key in _AUTHOR_PATH_KEYS and isinstance(value, str):
            try:
                yield relative(value, authored=True)
            except ReadBoundary:
                # Some legacy fields accept an absolute path; the web does not open it.
                pass


def media_kind(rel):
    return _MEDIA_TYPES.get(Path(rel).suffix.casefold())


LOCAL_DELIVERY_DIRS = ("output/最终交付", "output/delivery")
DELIVERY_RECORD_FILES = ("creative-manifest.json", "independent-final-acceptance.json")
FINAL_ATTACHMENTS = ("cover-3x4.png", "cover-4x3.png", "remix.m4a")
_DELIVERY_RAW_LIMIT = 1024


class DeliveryEntriesLimit(ReadBoundary):
    """The total scan or the number of possible delivery members exceeded its limit."""


def is_local_delivery_path(rel):
    # Case-insensitive detection covers Windows aliases; actual authorization
    # below still requires the exact canonical relative path in verified evidence.
    parts = rel.split("/")
    return len(parts) >= 2 and "/".join(parts[:2]).casefold() in {
        name.casefold() for name in LOCAL_DELIVERY_DIRS}


def is_short_preview_media(rel):
    parts = rel.split("/")
    return (len(parts) == 3 and "/".join(parts[:2]).casefold() == "output/delivery"
            and parts[2].casefold().startswith("preview-") and media_kind(rel) is not None)


def delivery_members(folder, base):
    """List possible evidence without letting unrelated files consume evidence slots."""
    limit = 64 if base == "output/delivery" else 32
    selected = []
    with os.scandir(folder) as entries:
        for count, entry in enumerate(entries, 1):
            if count > _DELIVERY_RAW_LIMIT:
                raise DeliveryEntriesLimit("独立交付目录超过扫描上限")
            # Only names are inspected here, with no traversal or file opening.
            # All MP4s are candidates, including unregistered preview-prefixed names.
            name = entry.name
            if (name.casefold() not in (*DELIVERY_RECORD_FILES, "short-preview.json", "short-covers.json",
                                        "remix-approval.json", *FINAL_ATTACHMENTS)
                    and Path(name).suffix.casefold() not in {".mp4", ".srt", ".lrc", ".txt"}
                    and not is_short_preview_media(f"{base}/{name}")):
                continue
            if len(selected) == limit:
                raise DeliveryEntriesLimit("独立交付目录超过可核验条目上限")
            selected.append(folder / name)
    return sorted(selected, key=lambda item: item.name)


def local_delivery_observation(root):
    """Only metadata of bounded direct members; never authorize or read their bytes."""
    observations = []
    for base in LOCAL_DELIVERY_DIRS:
        try:
            folder, info = checked(root, base, directory=True)
            reject_nested(root, base, directory=True)
            observations.append((base, _version(info)))
            for entry in delivery_members(folder, base):
                rel = relative(base + "/" + entry.name)
                try:
                    _, member = checked(root, rel)
                    observations.append((rel, _version(member)))
                except (OSError, ReadBoundary):
                    observations.append((rel, "unavailable"))
        except FileNotFoundError:
            continue
        except (OSError, ReadBoundary):
            observations.append((base, "unavailable"))
    return sorted(observations, key=lambda row: row[0])


def _scope(rel, declared, *, verified_delivery=False):
    parts = rel.split("/")
    if any(p.startswith((".", "_")) or _SENSITIVE.search(p) for p in parts):
        return False
    if is_local_delivery_path(rel):
        return bool(verified_delivery and len(parts) == 3 and
                    (Path(rel).suffix.lower() == ".mp4" or is_short_preview_media(rel)
                     or parts[2] in FINAL_ATTACHMENTS) and rel in declared)
    if rel in declared or rel in {"character_ref.png", "character_ref.jpg", "character_ref.webp"}:
        return True
    if len(parts) < 2:
        return False
    if parts[0] in _MEDIA_DIRS:
        # Even within a media folder do not cross into an embedded project.
        return not {"projects", "workflows", "config", "backup", "backups", "scripts"}.intersection(parts[1:-1])
    if parts[0] == "output":
        if len(parts) == 2:
            return True
        if parts[1:3] in (["soundtrack", "assets"], ["soundtrack", "mixes"]):
            from .soundtrack import is_soundtrack_media
            return is_soundtrack_media(rel)
        if parts[1:3] == ["review", "quality"]:
            return (
                len(parts) == 7 and parts[3] in {"anchor", "preview", "image", "tail", "video"}
                and parts[4].isdigit() and Path(parts[-1]).stem == "asset"
            )
        if parts[1:3] == ["review", "storyboards"]:
            return len(parts) == 6 and parts[4] == "assets"
        if parts[1] == "asset_tasks":
            return len(parts) == 7 and parts[4] == "attempts" and Path(parts[-1]).stem == "candidate"
        if parts[1:3] == ["production", "candidates"]:
            return len(parts) == 6 and Path(parts[-1]).stem == "candidate"
        return any(tuple(parts[:len(base)]) == base for base in _OUTPUT_DIRS)
    return False


def _media_header(rel, header):
    suffix = Path(rel).suffix.casefold()
    if suffix == ".png":
        return header.startswith(b"\x89PNG\r\n\x1a\n")
    if suffix in {".jpg", ".jpeg"}:
        return header.startswith(b"\xff\xd8\xff")
    if suffix == ".gif":
        return header[:6] in {b"GIF87a", b"GIF89a"}
    if suffix == ".webp":
        return header[:4] == b"RIFF" and header[8:12] == b"WEBP"
    if suffix in {".mp4", ".mov", ".m4a"}:
        return header[4:8] in {b"ftyp", b"moov", b"mdat", b"wide", b"free"}
    if suffix in {".mkv", ".webm"}:
        return header.startswith(b"\x1aE\xdf\xa3")
    if suffix == ".wav":
        return header[:4] in {b"RIFF", b"RF64"} and header[8:12] == b"WAVE"
    if suffix == ".flac":
        return header.startswith(b"fLaC")
    if suffix in {".ogg", ".opus"}:
        return header.startswith(b"OggS")
    if suffix in {".mp3", ".aac"}:
        return (suffix == ".mp3" and header.startswith(b"ID3")) or (
            len(header) >= 2 and header[0] == 255 and header[1] & 0xe0 == 0xe0
        )
    return False


@contextmanager
def open_media_file(root, rel, declared, *, verified_delivery=False):
    rel = relative(rel)
    if not media_kind(rel) or not _scope(rel, declared, verified_delivery=verified_delivery):
        raise ReadBoundary("媒体不在工程允许范围")
    with stream(root, rel, limit=MEDIA_LIMIT) as (handle, info):
        reject_nested(root, rel)
        if not _media_header(rel, handle.read(16)):
            raise ReadBoundary("文件签名不匹配受支持的媒体格式")
        handle.seek(0)
        yield handle, info


def local_media(root, rel, declared):
    with open_media_file(root, rel, declared) as (_, info):
        return info


def observe_media(root, declared):
    """Use the same bounded namespace as inventory, but never open media bytes."""
    candidates = sorted(rel for rel in declared if media_kind(rel))
    paths = set(candidates[:4096]) | {"character_ref.png", "character_ref.jpg", "character_ref.webp"}
    todo = [(name, 0, True) for name in sorted(_MEDIA_DIRS, reverse=True)]
    todo += ([("/".join(parts), 0, True) for parts in sorted(_OUTPUT_DIRS, reverse=True)]
             + [("output", 0, False)])
    scanned = 0
    truncated = len(candidates) > 4096
    while todo:
        base, depth, recursive = todo.pop()
        try:
            folder, _ = checked(root, base, directory=True)
            if depth and (folder / "project.json").is_file():
                continue
            entries = _entries(folder, limit=min(_MAX_ENTRIES - scanned, 4096))
        except FileNotFoundError:
            continue
        except ReadBoundary as exc:
            if str(exc) == "目录项目数超过工作台枚举上限":
                truncated = True
            continue
        except OSError:
            continue
        scanned += len(entries)
        for entry in entries:
            try:
                rel = relative(base + "/" + entry.name)
            except ReadBoundary:
                continue
            if media_kind(rel):
                paths.add(rel)
            elif recursive and depth < 10 and not any(x.startswith((".", "_")) for x in rel.split("/")):
                # Skip non-directories here to avoid further directory reads.
                try:
                    if entry.is_dir(follow_symlinks=False):
                        todo.append((rel, depth + 1, True))
                except OSError:
                    pass
        if scanned >= _MAX_ENTRIES:
            truncated = True
            break
    observed = []
    known_dirs = set()
    for rel in sorted(paths):
        if not _scope(rel, declared):
            continue
        try:
            path, info = checked(root, rel)
            if path.parent not in known_dirs:
                reject_nested(root, rel, cache=known_dirs)
            if 0 < info.st_size <= MEDIA_LIMIT:
                observed.append((rel, _version(info)))
        except (OSError, ReadBoundary):
            continue
    # Do not add unverified independent media to the inventory. Its direct
    # metadata still participates in the viewer's revision so conditional GETs
    # notice changed/add/remove report and media files without hashing bytes.
    payload = json.dumps([truncated, observed, local_delivery_observation(root)],
                         ensure_ascii=True, separators=(",", ":"))
    return [rel for rel, _ in observed], truncated, hashlib.sha256(payload.encode("ascii")).hexdigest()


def inventory(root, declared, *, limit=1200):
    observed, truncated, revision = observe_media(root, declared)
    rows = []
    for rel in observed:
        try:
            info = local_media(root, rel, declared)
        except (OSError, ReadBoundary):
            continue
        if len(rows) == limit:
            truncated = True
            break
        rows.append({"path": rel, "name": Path(rel).name, "kind": media_kind(rel), "size": info.st_size,
                     "version": f"{info.st_mtime_ns:x}-{info.st_ctime_ns:x}"})
    return rows, truncated, revision


def _entries(folder, *, limit):
    # Entry types are traversal hints. File opens always verify the full path.
    with os.scandir(folder) as entries:
        selected = list(islice(entries, limit + 1))
    if len(selected) > limit:
        raise ReadBoundary("目录项目数超过工作台枚举上限")
    return sorted(selected, key=lambda entry: entry.name)


def children(folder, *, limit=1024):
    return [folder / entry.name for entry in _entries(folder, limit=limit)]


def check_evidence(root, sources):
    """Bound legacy observer inputs before calling core readers that assume a local project."""
    working = [(name, directory, 0) for name, directory in sources]
    scanned = 0
    payload = 0
    versions = []
    known_dirs = set()

    def record(rel, info, depth):
        nonlocal scanned, payload
        scanned += 1
        if scanned > _MAX_ENTRIES or depth > 10:
            raise ReadBoundary("状态证据超过工作台枚举上限")
        versions.append((rel, _version(info)))
        if stat.S_ISREG(info.st_mode):
            limit = CANDIDATE_LIMIT if media_kind(rel) else 32 << 20
            payload += info.st_size
            if info.st_size > limit or payload > 3 << 30:
                raise ReadBoundary("状态证据超过工作台文件大小上限")

    while working:
        rel, directory, depth = working.pop()
        try:
            path, info = checked(root, rel, directory=directory)
            if (path if directory else path.parent) not in known_dirs:
                reject_nested(root, rel, directory=directory, cache=known_dirs)
        except FileNotFoundError:
            continue
        record(rel, info, depth)
        if directory:
            observed_files = False
            for entry in _entries(path, limit=2048):
                name = rel + "/" + entry.name
                # Locks and known temporary files are not candidate decisions.
                if entry.name.startswith((".asset-", ".quality-", ".stage-")):
                    continue
                if entry.is_dir(follow_symlinks=False):
                    working.append((name, True, depth + 1))
                    continue
                # Only collect metadata under this checked folder. Never open a file here.
                relative(name)
                try:
                    leaf = _info(path / entry.name, directory=False)
                except FileNotFoundError:
                    continue
                record(name, leaf, depth + 1)
                observed_files = True
            if observed_files and _version(checked(root, rel, directory=True)[1]) != _version(info):
                raise ReadBoundary("读取期间证据目录发生变化")
    return sorted(versions)
