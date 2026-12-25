"""Direct loopback-only transport for explicitly authorized workbench operations."""
from __future__ import annotations

from contextlib import contextmanager
import http.client
import re
import socket
import time
from urllib.parse import urlsplit
import urllib.request

from core.comfy import client, environment

_HISTORY = re.compile(r"/history/[A-Za-z0-9_-]{1,128}\Z")
_QUERY = re.compile(r"max_last_history_items=[0-9]{1,10}\Z")
_READ_CAP = 64 << 20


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
            connection.request(method, path, body=request.data, headers=headers)
            response = connection.getresponse()
            if response.status != 200:
                raise client.ComfyRequestError("本机 ComfyUI 返回 HTTP 错误；未跟随重定向",
                                               status=response.status,
                                               transient=response.status == 429 or 500 <= response.status <= 599)
            if response.getheader("Content-Encoding") not in (None, "identity"):
                raise client.ComfyRequestError("工作台不接受编码后的 ComfyUI 响应")
            body = bytearray()
            while len(body) <= _READ_CAP:
                if time.monotonic() >= deadline:
                    raise TimeoutError("本机 ComfyUI 响应超过时限")
                chunk = response.read1(min(128 << 10, _READ_CAP + 1 - len(body)))
                if not chunk:
                    break
                body.extend(chunk)
            if len(body) > _READ_CAP:
                raise client.ComfyRequestError("工作台服务响应超限")
            declared = response.getheader("Content-Length")
            if declared is not None and (not declared.isascii() or not declared.isdigit() or
                                         len(declared) > 12 or len(body) != int(declared)):
                raise client.ComfyRequestError("本机 ComfyUI 返回不完整的响应", transient=True)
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
            return ((path in {"/system_stats", "/object_info", "/history"} or _HISTORY.fullmatch(path))
                    and (not query or (path == "/history" and _QUERY.fullmatch(query))))
        return method == "POST" and not query and path in {"/upload/image", "/prompt"}

@contextmanager
def native_loopback_transport():
    """Keep every native core HTTP call in this thread inside the local boundary."""
    from .job_monitor import _selected_endpoint

    transport = LoopbackTransport(_selected_endpoint())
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
