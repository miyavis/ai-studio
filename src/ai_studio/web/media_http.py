"""Serve only prevalidated local media with single-range seeking, no HTML or SVG."""
from __future__ import annotations

import hashlib
import re
from pathlib import Path
from ai_studio.web.reads.model import open_media
from ai_studio.web.reads.short_preview import VerifiedPreview

from fastapi import HTTPException, Request
from starlette.responses import StreamingResponse, Response

MIME = {
    ".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".webp": "image/webp",
    ".gif": "image/gif", ".mp4": "video/mp4", ".webm": "video/webm", ".mkv": "video/x-matroska",
    ".mov": "video/quicktime", ".wav": "audio/wav", ".flac": "audio/flac", ".mp3": "audio/mpeg",
    ".ogg": "audio/ogg", ".m4a": "audio/mp4", ".aac": "audio/aac", ".opus": "audio/ogg",
}
_RANGE = re.compile(r"^bytes=(\d*)-(\d*)$")
CHUNK = 256 * 1024


def serve_media(request: Request, root: Path, relative: str, expected_sha256: str | None = None, *, opener=open_media):
    media_type = MIME.get(Path(relative).suffix.lower())
    if not media_type:
        raise HTTPException(404, "不支持此媒体格式")
    stream = opener(root, relative, expected_sha256=expected_sha256)
    try:
        opened = stream.__enter__()
        fh, info = opened
        size = info.st_size
    except (OSError, ValueError) as exc:
        raise HTTPException(404, "媒体不可用") from exc
    closed = False
    def close():
        nonlocal closed
        if not closed:
            closed = True
            # The stream also rechecks file metadata at exit.
            stream.__exit__(None, None, None)

    if expected_sha256 is not None:
        if not re.fullmatch(r"[a-f0-9]{64}", expected_sha256):
            close()
            raise HTTPException(400, "媒体摘要无效")
        if size > 2 * 1024**3:
            close()
            raise HTTPException(413, "需绑定摘要的审核媒体超过可核验上限")
    if expected_sha256 is not None and not isinstance(opened, VerifiedPreview):
        try:
            digest = hashlib.sha256()
            while chunk := fh.read(CHUNK):
                digest.update(chunk)
            if digest.hexdigest() != expected_sha256:
                raise HTTPException(409, "审核媒体已改变，请重新获取证据")
            fh.seek(0)
        except BaseException:
            close()
            raise
    start, end = 0, size - 1
    headers = {"Accept-Ranges": "bytes", "Content-Disposition": "inline", "Cache-Control": "no-store"}
    status = 200
    raw_range = request.headers.get("range")
    if raw_range is not None:
        match = _RANGE.fullmatch(raw_range) if len(raw_range) < 100 else None
        try:
            if not match or size <= 0 or (not match.group(1) and not match.group(2)):
                raise ValueError()
            a, b = match.groups()
            if a:
                start = int(a)
                end = min(int(b), size - 1) if b else size - 1
            else:
                suffix = int(b)
                if suffix <= 0:
                    raise ValueError()
                start = max(0, size - suffix)
                end = size - 1
            if not 0 <= start <= end < size:
                raise ValueError()
        except ValueError:
            close()
            return Response(status_code=416, headers={**headers, "Content-Range": f"bytes */{size}"})
        status = 206
        headers["Content-Range"] = f"bytes {start}-{end}/{size}"
    length = max(0, end - start + 1)
    headers["Content-Length"] = str(length)
    if request.method == "HEAD" or length == 0:
        close()
        return Response(status_code=status, headers=headers, media_type=media_type)

    def chunks():
        try:
            fh.seek(start)
            remaining = length
            while remaining:
                data = fh.read(min(CHUNK, remaining))
                if not data:
                    break
                remaining -= len(data)
                yield data
        finally:
            close()

    from starlette.background import BackgroundTask
    return StreamingResponse(chunks(), status_code=status, headers=headers, media_type=media_type,
                             background=BackgroundTask(close))
