"""Small, explicit trust boundary for the loopback workbench HTTP API."""
from __future__ import annotations

import ipaddress
import re

from fastapi import Request
from starlette.responses import JSONResponse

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


def allowed_request(request: Request):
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
        return reject(405, "工作台仅支持只读 GET / HEAD 请求")
    return None
