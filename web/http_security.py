"""Small, explicit trust boundary for the loopback workbench HTTP API."""
from __future__ import annotations

import ipaddress
import json
import re
import secrets
from urllib.parse import urlsplit

from fastapi import HTTPException, Request
from starlette.responses import JSONResponse

MAX_BODY = 128 * 1024
HOST = re.compile(r"^(?:localhost|127\.0\.0\.1|\[::1\])(?::([1-9][0-9]{0,4}))?$", re.I)
SECURITY_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
    "X-Frame-Options": "DENY",
    "Cross-Origin-Resource-Policy": "same-origin",
    "Cache-Control": "no-store",
    "Content-Security-Policy": (
        "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
        "img-src 'self' data: blob:; media-src 'self' blob:; connect-src 'self'; "
        "object-src 'none'; frame-src 'none'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'"
    ),
}


def reject(status, message):
    return JSONResponse({"status": "blocked", "error": message}, status_code=status, headers=SECURITY_HEADERS)


def _loopback(host: str) -> bool:
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def allowed_request(request: Request, token: str):
    host = request.headers.get("host", "")
    match = HOST.fullmatch(host)
    if not match or (match.group(1) and int(match.group(1)) > 65535):
        return reject(403, "只允许 localhost / 127.0.0.1 本机访问")
    if not request.client or not _loopback(request.client.host):
        return reject(403, "拒绝非回环网络访问")
    origin = request.headers.get("origin")
    if origin is not None and origin.lower() != f"http://{host.lower()}":
        return reject(403, "拒绝跨源请求")
    if request.headers.get("sec-fetch-site", "").lower() == "cross-site":
        return reject(403, "拒绝跨站请求")
    if request.method not in ("GET", "HEAD"):
        if request.method != "POST":
            return reject(405, "不支持该 HTTP 方法")
        if origin is None:
            return reject(403, "写操作须由本机同源页面发起")
        supplied = request.headers.get("x-studio-token", "")
        if not supplied.isascii() or not secrets.compare_digest(supplied, token):
            return reject(403, "工作台会话已失效，请刷新")
        if request.headers.get("content-type", "").split(";", 1)[0].strip().lower() != "application/json":
            return reject(415, "请求必须是 application/json")
        content_length = request.headers.get("content-length")
        if content_length is not None:
            try:
                if not 0 <= int(content_length) <= MAX_BODY:
                    return reject(413, "请求内容过大")
            except ValueError:
                return reject(400, "无效请求长度")
    return None


def _unique_pairs(pairs):
    output = {}
    for k, v in pairs:
        if k in output:
            raise ValueError("JSON 字段重复")
        output[k] = v
    return output


def _invalid_constant(_):
    raise ValueError("JSON 不能包含非有限值")


async def read_action(request: Request) -> dict:
    data = bytearray()
    async for chunk in request.stream():
        if len(data) + len(chunk) > MAX_BODY:
            raise HTTPException(413, "请求内容过大")
        data.extend(chunk)
    try:
        body = json.loads(data, object_pairs_hook=_unique_pairs, parse_constant=_invalid_constant)
    except (ValueError, UnicodeError, RecursionError) as exc:
        raise HTTPException(400, "无效的 JSON 请求") from exc
    if not isinstance(body, dict) or not isinstance(body.get("type"), str):
        raise HTTPException(400, "需要结构化的操作类型")
    return body
