"""Direct loopback-only transport for explicitly authorized ComfyUI operations."""
from __future__ import annotations

from contextlib import contextmanager
import http.client
import hashlib
import json
import re
import socket
import time
from urllib.parse import urlsplit
import urllib.request

from ai_studio.core.comfy import client, environment

_HISTORY = re.compile(r"/history/[A-Za-z0-9_-]{1,128}\Z")
_QUERY = re.compile(r"(?:max_last_history_items=[0-9]{1,10}|max_items=64)\Z")
_READ_CAP = 64 << 20
_REJECTION_CAP = 1 << 20
# Native server's validation branches return HTTP 400 before queue.put().
# A bare 400, HTML, partial/invalid JSON or intermediary failure is not proof.
_PROMPT_REJECTION_TYPES = {"invalid_prompt_id", "no_prompt", "missing_node_type",
                           "prompt_no_outputs", "prompt_outputs_failed_validation"}


def _rejection_evidence(raw):
    def unique(pairs):
        value = {}
        for key, content in pairs:
            if key in value:
                raise ValueError("duplicate response field")
            value[key] = content
        return value

    try:
        body = json.loads(raw.decode("utf-8"), object_pairs_hook=unique)
    except (ValueError, UnicodeError):
        return None
    if not isinstance(body, dict) or set(body) != {"error", "node_errors"}:
        return None
    err = body["error"]
    if (not isinstance(err, dict) or not isinstance(err.get("type"), str)
            or err["type"] not in _PROMPT_REJECTION_TYPES
            or not isinstance(err.get("message"), str) or not isinstance(body["node_errors"], dict)):
        return None
    return {"http_status": 400, "error_type": err["type"],
            "response_sha256": hashlib.sha256(raw).hexdigest()}


class LoopbackTransport:
    """No proxies, DNS escapes, redirects or send retries.

    Only loopback connection refusal before the first byte is written permits
    trying the other configured-localhost address family.
    """
    def __init__(self, selected):
        if not environment.loopback(selected):
            raise ValueError("工作台作业仅支持已选本机 ComfyUI")
        self.base = selected.rstrip("/")
        self.origin = urlsplit(self.base)

    def _connect(self, deadline):
        url = self.origin
        constructor = http.client.HTTPSConnection if url.scheme == "https" else http.client.HTTPConnection
        addresses = ("127.0.0.1", "::1") if url.hostname == "localhost" else (url.hostname,)
        for address in addresses:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                break
            connection = constructor(url.hostname, port=url.port, timeout=remaining)
            # Preserve HTTPS server name verification but connect to a numeric
            # loopback address even if local name resolution has been changed.
            def socket_factory(target, timeout, source_address, addr=address):
                return socket.create_connection((addr, target[1]), timeout, source_address)
            connection._create_connection = socket_factory
            try:
                connection.connect()
                return connection
            except ConnectionRefusedError:
                connection.close()
            except BaseException:
                connection.close()
                raise
        raise TimeoutError("本机 ComfyUI 不可访问")

    def __call__(self, request, timeout, _operation):
        parsed = urlsplit(request.full_url)
        method = request.get_method()
        url = self.origin
        if (parsed.scheme != url.scheme or parsed.netloc != url.netloc or parsed.fragment
                or not self._allowed(method, parsed.path, parsed.query)):
            raise client.ComfyRequestError("工作台拒绝未经批准的本机服务操作")
        connection = response = None
        deadline = time.monotonic() + max(0.001, min(30.0, timeout))
        path = parsed.path + ("?" + parsed.query if parsed.query else "")
        headers = {"Connection": "close", "Host": url.netloc}
        mime = request.get_header("Content-type")
        if mime:
            headers["Content-Type"] = mime
        try:
            connection = self._connect(deadline)
            # HTTPConnection detaches its socket on Connection: close.
            sock = connection.sock

            def refresh_timeout():
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise TimeoutError("ComfyUI request deadline exceeded")
                sock.settimeout(remaining)

            refresh_timeout()
            connection.request(method, path, body=request.data, headers=headers)
            refresh_timeout()
            response = connection.getresponse()
            rejected_prompt = response.status == 400 and method == "POST" and parsed.path == "/prompt"
            if response.status != 200 and not rejected_prompt:
                raise client.ComfyRequestError("本机 ComfyUI 返回 HTTP 错误；未跟随重定向",
                                               status=response.status,
                                               transient=response.status == 429 or 500 <= response.status <= 599)
            if response.getheader("Content-Encoding") not in (None, "identity"):
                raise client.ComfyRequestError("工作台不接受编码后的 ComfyUI 响应")
            cap = _REJECTION_CAP if rejected_prompt else _READ_CAP
            body = bytearray()
            while len(body) <= cap and not response.isclosed():
                refresh_timeout()
                chunk = response.read1(min(128 << 10, cap + 1 - len(body)))
                if not chunk:
                    break
                body.extend(chunk)
            if len(body) > cap:
                raise client.ComfyRequestError("工作台服务响应超限")
            declared = response.getheader("Content-Length")
            if declared is not None and (not declared.isascii() or not declared.isdigit() or
                                         len(declared) > 12 or len(body) != int(declared)):
                raise client.ComfyRequestError("本机 ComfyUI 返回不完整的响应", transient=True)
            if rejected_prompt:
                mime = (response.getheader("Content-Type") or "").split(";", 1)[0].strip().lower()
                evidence = _rejection_evidence(bytes(body)) if mime == "application/json" else None
                error = client.ComfyRequestError("本机 ComfyUI 拒绝工作流校验" if evidence else
                                                 "本机返回无法确认的 HTTP 400；不得重投", status=400)
                if evidence is not None:
                    error.prompt_rejection = evidence
                raise error
            return bytes(body)
        except (OSError, http.client.HTTPException) as exc:
            raise client.ComfyRequestError("读取本机 ComfyUI 服务失败", transient=True) from exc
        finally:
            if response is not None:
                response.close()
            if connection is not None:
                connection.close()

    @staticmethod
    def _allowed(method, path, query):
        if method == "GET":
            return ((path in {"/system_stats", "/object_info", "/history", "/experiment/models"} or _HISTORY.fullmatch(path))
                    and (not query or (path == "/history" and _QUERY.fullmatch(query))))
        return method == "POST" and not query and path in {"/upload/image", "/prompt"}

@contextmanager
def scoped_loopback_transport(selected):
    """Keep every native core HTTP call in this thread inside the local boundary."""
    transport = LoopbackTransport(selected)
    default = client.COMFY_URL.rstrip("/")

    def read(request, timeout, operation):
        # A few pre-existing adapters concatenate COMFY_URL directly. On
        # Windows the approved listener can differ from the process default;
        # remap only those known read-only lookups, never a prompt or upload.
        if default != transport.base and request.get_method() == "GET" and environment.loopback(default):
            parsed, original = urlsplit(request.full_url), urlsplit(default)
            if ((parsed.scheme, parsed.netloc) == (original.scheme, original.netloc)
                    and not parsed.query and not parsed.fragment
                    and (parsed.path == "/object_info" or _HISTORY.fullmatch(parsed.path))):
                request = urllib.request.Request(transport.base + parsed.path, method="GET")
        return transport(request, timeout, operation)

    with client.scoped_transport(transport.base, read):
        yield
