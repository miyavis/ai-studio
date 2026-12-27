"""Bounded project-local IO and cross-process locks for immutable asset records."""
from __future__ import annotations

from contextlib import contextmanager
import errno
import hashlib
import io
import json
import os
from pathlib import Path, PureWindowsPath
import re
import stat
import tempfile

from PIL import Image, ImageFile

from ai_studio.core.project.file_identity import matches_open_path, same_snapshot
from ai_studio.core.media.metadata import measured


_IMAGE_LIMIT = 64 * 1024 ** 2
_JSON_LIMIT = 2 * 1024 ** 2
_FORMATS = {".png": ("PNG", "image/png"), ".jpg": ("JPEG", "image/jpeg"),
            ".jpeg": ("JPEG", "image/jpeg"), ".webp": ("WEBP", "image/webp")}
_RESERVED = re.compile(r"(?:CON|PRN|AUX|NUL|COM[0-9¹²³]|LPT[0-9¹²³])(?:\..*)?\Z", re.I)
_REPARSE = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)
_BAD_PATH = set('<>:"|?*')


def fail(condition, message):
    if not condition:
        raise ValueError(message)


def ident(value, size, label):
    fail(isinstance(value, str) and len(value) == size and re.fullmatch(r"[a-f0-9]+", value),
         f"invalid {label}: expected {size} lowercase hex characters")
    return value


def sha(data):
    return hashlib.sha256(data).hexdigest()


def encoded(value):
    return (json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False) + "\n").encode("utf-8")


def _info(path):
    st = path.lstat()
    fail(not (stat.S_ISLNK(st.st_mode) or getattr(st, "st_file_attributes", 0) & _REPARSE),
         "unsafe symlink or reparse point in asset path")
    return st


def root_path(root):
    root = Path(root).absolute()
    # Reject redirected project roots as well as redirected descendants.
    for path in [*reversed(root.parents), root]:
        fail(stat.S_ISDIR(_info(path).st_mode), "asset project must be a directory")
    return root.resolve(strict=True)


def relative(value):
    fail(isinstance(value, str) and 0 < len(value) <= 1000, "invalid project-relative asset path")
    raw = value.replace("\\", "/")
    parts = raw.split("/")
    fail(not PureWindowsPath(raw).anchor and all(part and part not in (".", "..")
         and part == part.strip().rstrip(". ") and not _RESERVED.fullmatch(part)
         and not any(ch in _BAD_PATH or ord(ch) < 32 for ch in part) for part in parts),
         "invalid project-relative asset path")
    return "/".join(parts)


def checked(root, rel, *, mkdir=False):
    return _checked_path(root, relative(rel).split("/"), mkdir=mkdir)[0]


def _checked_path(root, parts, *, mkdir=False, required=False):
    path = root
    for i, part in enumerate(parts):
        path /= part
        parent = i < len(parts) - 1
        try:
            st = _info(path)
        except FileNotFoundError:
            if required:
                raise
            if not (parent and mkdir):
                st = None
                continue
            try:
                path.mkdir()
            except FileExistsError:
                pass
            st = _info(path)
        fail(stat.S_ISDIR(st.st_mode) if parent else stat.S_ISREG(st.st_mode),
             "asset path must resolve to regular files/directories")
    return path, st


def directory(root, rel):
    # The leaf sentinel is not opened, and its parents must already be safe.
    return checked(root, rel + "/_probe").parent


def _state(stat_):
    return (stat_.st_dev, stat_.st_ino, stat_.st_size, stat_.st_mtime_ns, stat_.st_ctime_ns)


def version(root, rel):
    _, info = _checked_path(root, relative(rel).split("/"), required=True)
    return _state(info)


@contextmanager
def verified_read(root, rel, before, *, single_link=False, reject=fail,
                  open_message="asset file changed while opening",
                  read_message="asset file changed while reading"):
    """Pin a checked regular path and independently recheck path and handle."""
    parts = relative(rel).split("/")
    path, initial = _checked_path(root, parts, required=True)
    reject(_state(initial) == before and stat.S_ISREG(initial.st_mode)
           and (not single_link or initial.st_nlink == 1), open_message)

    def unchanged():
        return same_snapshot(initial, _checked_path(root, parts, required=True)[1])

    with path.open("rb") as stream:
        opened = os.fstat(stream.fileno())
        reject(matches_open_path(initial, opened) and unchanged(), open_message)
        yield stream
        reject(same_snapshot(opened, os.fstat(stream.fileno())) and unchanged(), read_message)


def bounded(root, rel, limit):
    before = version(root, rel)
    fail(0 < before[2] <= limit, "asset file is empty or exceeds its size limit")
    with verified_read(root, rel, before) as stream:
        data = stream.read(before[2] + 1)
    fail(len(data) == before[2], "asset file changed while reading")
    return data


def _unique(pairs):
    obj = {}
    for key, value in pairs:
        fail(key not in obj, "duplicate key in asset receipt")
        obj[key] = value
    return obj


def document(root, rel):
    raw = bounded(root, rel, _JSON_LIMIT)
    obj = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique)
    fail(isinstance(obj, dict), "asset receipt must be an object")
    # This also rejects non-finite values and noncanonical envelope edits.
    fail(encoded(obj) == raw, "invalid or changed asset receipt encoding")
    return obj


def publish(root, rel, data, *, guard=None):
    path = checked(root, rel, mkdir=True)
    path_parts = PureWindowsPath(rel).parts
    ancestor_rels = ["/".join(path_parts[:n]) for n in range(1, len(path_parts))]

    def directories():
        out = []
        for sub in ancestor_rels:
            st = _info(directory(root, sub))
            out.append((st.st_dev, st.st_ino))
        return tuple(out)

    initial = directories()
    tmp = None
    try:
        with tempfile.NamedTemporaryFile(dir=path.parent, prefix=".asset-", delete=False) as stream:
            tmp = Path(stream.name)
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        tmp_rel = tmp.relative_to(root).as_posix()
        tmp_version = version(root, tmp_rel)
        if guard is not None:
            guard()
        fail(directories() == initial and version(root, tmp_rel) == tmp_version,
             "asset record directory or staged bytes changed")
        checked(root, rel)
        try:
            os.link(tmp, path)
        except FileExistsError:
            current = bounded(root, rel, len(data))
            fail(current == data, "asset record is immutable and differs from the existing file")
    finally:
        if tmp is not None:
            try:
                same_dir = directories() == initial
            except (OSError, ValueError):
                same_dir = False
            if same_dir:
                tmp.unlink(missing_ok=True)


def image(root, pin, *, decode=True):
    fail(isinstance(pin, dict), "asset pin must be an object")
    rel = relative(pin.get("path"))
    digest = ident(pin.get("sha256"), 64, "asset SHA-256")
    suffix = Path(rel).suffix.lower()
    fail(suffix in _FORMATS, "asset must be PNG, JPEG or WebP")
    data = bounded(root, rel, _IMAGE_LIMIT)
    fail(sha(data) == digest, "asset SHA-256 changed")
    record = {"path": rel, "sha256": digest}
    if decode:
        key = ("ledger-image", digest, suffix, Image.MAX_IMAGE_PIXELS, ImageFile.LOAD_TRUNCATED_IMAGES)
        record.update(measured(key, lambda: image_metadata(data, suffix)))
    return record, data, _FORMATS[suffix][1]


def image_metadata(data, suffix):
    """Decode exactly the supported, upright still formats accepted by the ledger."""
    try:
        with Image.open(io.BytesIO(data)) as img:
            fail(img.format == _FORMATS[suffix][0] and not getattr(img, "is_animated", False)
                 and 0 < img.width * img.height <= 32 * 1024 ** 2,
                 "asset must be a bounded, non-animated image matching its extension")
            orientation = img.getexif().get(274,1)
            fail(type(orientation) is int and orientation == 1, "asset image must have upright EXIF orientation")
            img.load()
            return {"width": img.width, "height": img.height, "format": img.format}
    except (OSError, SyntaxError, Image.DecompressionBombError) as exc:
        raise ValueError("asset does not decode as a complete still image") from exc


@contextmanager
def claim(root, base, *, create):
    """An open OS lock, released automatically if the rendering process exits."""
    rel = base + "/claim.lock"
    path = checked(root, rel, mkdir=create)
    if create and not path.exists():
        try:
            with path.open("xb"):
                pass
        except FileExistsError:
            pass
        path = checked(root, rel)
    if not path.exists():
        yield True
        return
    state = version(root, rel)
    with path.open("r+b") as stream:
        fail(_state(os.fstat(stream.fileno()))[:4] == state[:4] and version(root, rel) == state,
             "asset claim changed while opening")
        stream.seek(0)
        if os.name == "nt":
            import msvcrt
            lock = lambda: msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
            unlock = lambda: msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl
            lock = lambda: fcntl.flock(stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            unlock = lambda: fcntl.flock(stream.fileno(), fcntl.LOCK_UN)
        acquired = False
        try:
            lock()
            acquired = True
        except OSError as exc:
            if exc.errno not in (errno.EACCES, errno.EAGAIN, errno.EDEADLK):
                raise
        try:
            yield acquired
        finally:
            if acquired:
                stream.seek(0)
                unlock()
