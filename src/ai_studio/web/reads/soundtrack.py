"""Allow only exact, current soundtrack ledger-bound local audio media."""
from __future__ import annotations

import re

from . import paths

_ASSET = re.compile(r"output/soundtrack/assets/([^/]+)/([a-f0-9]{64})/audio\.(?:wav|flac|mp3)\Z")
_MIX = re.compile(r"output/soundtrack/mixes/[a-f0-9]{64}/mix\.wav\Z")
_HASH = re.compile(r"[a-f0-9]{64}\Z")


def is_soundtrack_media(rel):
    return isinstance(rel, str) and bool(_ASSET.fullmatch(rel) or _MIX.fullmatch(rel))


def soundtrack_view(root, problems):
    if "soundtrack" in problems:
        return {"status": "blocked", "assets": [], "timeline": {"status": "blocked"},
                "reason": "声音设计账本不可安全读取"}
    from ai_studio.core.soundtrack import status

    try:
        return status(root)
    except (OSError, ValueError, RuntimeError, TypeError, KeyError):
        return {"status": "blocked", "assets": [], "timeline": {"status": "blocked"},
                "reason": "声音设计资料不可读取或已经变化"}


def permit_soundtrack_media(root, rel, expected):
    if not isinstance(expected, str) or not _HASH.fullmatch(expected):
        raise paths.ReadBoundary("试听声音素材须绑定确切摘要")
    asset = _ASSET.fullmatch(rel)
    if asset:
        from ai_studio.core.soundtrack.library import read_asset
        # One requested asset, not an expensive rehash of the entire library
        # for every media Range. The real stream checks its digest again.
        row = read_asset(root, asset.group(1), asset.group(2))
    else:
        from ai_studio.core.soundtrack import require_mix
        row = require_mix(root)
    if row.get("path") != rel or row.get("sha256") != expected:
        raise paths.ReadBoundary("声音素材未绑定到当前可读审核记录")
