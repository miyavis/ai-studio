"""Compare path and open-handle file identity without mixing timestamp domains."""
from __future__ import annotations

import os
import stat

_WINDOWS = os.name == "nt"
_REPARSE = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)


def _identity(info):
    return (info.st_dev, info.st_ino, info.st_mode, info.st_nlink, info.st_size,
            info.st_mtime_ns, getattr(info, "st_birthtime_ns", None),
            getattr(info, "st_file_attributes", 0))


def same_snapshot(before, after):
    """Two observations from the SAME API must match, including change time."""
    return _identity(before) == _identity(after) and before.st_ctime_ns == after.st_ctime_ns


def matches_open_path(path_info, handle_info):
    """Cross-check identity before reading a file opened from a checked path.

    On Windows CPython can report creation time for lstat().st_ctime_ns and
    metadata change time for fstat().st_ctime_ns. When both expose birth time,
    compare that common field and all other identity fields across the APIs.
    Callers must separately recheck path->path and handle->handle snapshots,
    including ctime, before returning bytes. POSIX and older Windows runtimes
    without birth time retain the strict cross-API ctime comparison.
    """
    if not all(stat.S_ISREG(x.st_mode) and not getattr(x, "st_file_attributes", 0) & _REPARSE
               for x in (path_info, handle_info)):
        return False
    if _identity(path_info) != _identity(handle_info):
        return False
    if _WINDOWS and getattr(path_info, "st_birthtime_ns", None) is not None:
        return True
    return path_info.st_ctime_ns == handle_info.st_ctime_ns
