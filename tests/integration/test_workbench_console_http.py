"""Loopback HTTP regression for console assets and light project outlines.

Uses the actual ASGI server and stdlib client; independent of optional TestClient
versions/packages. No media generation, browser or live project is involved.
"""
from __future__ import annotations

import importlib.util
import json
from pathlib import Path
import re
import socket
import tempfile
import threading
import time
import unittest
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, urlopen


@unittest.skipUnless(importlib.util.find_spec("fastapi") and importlib.util.find_spec("uvicorn"), "optional web server")
class WorkbenchConsoleHttpTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import uvicorn
        from ai_studio.web.app import create_app
        temp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(temp.cleanup)
        root = Path(temp.name).resolve()
        cls.mv = "mv/\u5e73\u51e1\u7684\u65e5\u5b50"
        cls.comic = "comic/\u6545\u4e8b/\u7b2c\u4e00\u96c6"
        cls.bare = "mv/\u7a7a\u5de5\u7a0b"
        for pid, shots in [(cls.mv,[{"shot_id":1,"duration":2}]),(cls.comic,[{"shot_id":1,"duration":2},{"shot_id":2,"duration":2}]),(cls.bare,[])]:
            directory=root/pid
            directory.mkdir(parents=True)
            data={"title":pid,"shots":shots} if shots else {"title":pid}
            (directory/"project.json").write_text(json.dumps(data),encoding="utf-8")
        listener=socket.socket()
        cls.addClassCleanup(listener.close)
        listener.bind(("127.0.0.1",0)); listener.listen(32)
        cls.base="http://127.0.0.1:"+str(listener.getsockname()[1])
        server=uvicorn.Server(uvicorn.Config(create_app(root), log_level="error"))
        worker=threading.Thread(target=server.run,kwargs={"sockets":[listener]},daemon=True)
        def stop():
            server.should_exit=True
            worker.join(5)
        worker.start(); cls.addClassCleanup(stop)
        deadline=time.monotonic()+5
        while not server.started and worker.is_alive() and time.monotonic()<deadline:
            time.sleep(.025)
        if not server.started: raise RuntimeError("local test server failed to start")

    def get(self, path, *, method="GET", query=None):
        url=self.base+path+("?"+urlencode(query) if query else "")
        try:
            with urlopen(Request(url,method=method),timeout=5) as r:
                return r.status,dict(r.headers.items()),r.read()
        except HTTPError as exc:
            with exc:
                return exc.code,dict(exc.headers.items()),exc.read()

    def test_strict_script_policy_and_only_external_repo_script(self):
        status,headers,page=self.get("/")
        headers={k.lower():v for k,v in headers.items()}
        self.assertEqual(status,200)
        directives={part.strip().split()[0]:part.strip().split()[1:] for part in headers["content-security-policy"].split(";") if part.strip()}
        self.assertEqual(directives["script-src"],["'self'"])
        self.assertEqual(re.findall(rb"<script[^>]*>.*?</script>",page,re.S),[b'<script type="module" src="/static/app.js"></script>'])
        self.assertEqual(self.get("/static/app.js")[0],200)
        self.assertEqual(self.get("/static/content.js")[0],404)

    def test_outline_preserves_unicode_and_missing_or_unsafe_projects(self):
        for pid,kind,count in [(self.mv,"mv",1),(self.comic,"comic",2),(self.bare,"mv",0)]:
            status,headers,body=self.get("/api/project/outline",query={"project":pid})
            self.assertEqual(status,200,body)
            data=json.loads(body)
            self.assertTrue(data["outline"])
            self.assertEqual(data["kind"],kind)
            self.assertEqual(len(data["shots"]),count)
            self.assertNotIn("asset_tasks",data)
            self.assertNotIn("candidates",data)
            self.assertEqual({k.lower():v for k,v in headers.items()}["cache-control"],"no-store")
        for pid in ("mv/nonexistent","../outside","mv/../"+self.comic):
            self.assertEqual(self.get("/api/project/outline",query={"project":pid})[0],404)

    def test_favicon_is_same_origin_and_cached_without_caching_api(self):
        _,page_headers,page=self.get("/")
        self.assertIn(b'rel="icon"',page)
        self.assertIn(b'href="/favicon.ico"',page)
        status,headers,icon=self.get("/favicon.ico")
        headers={k.lower():v for k,v in headers.items()}
        self.assertEqual(status,200)
        self.assertEqual(headers["content-type"],"image/vnd.microsoft.icon")
        self.assertTrue(icon.startswith(b"\x00\x00\x01\x00"))
        self.assertLess(len(icon),8192)
        self.assertEqual(headers["cache-control"],"public, max-age=86400")
        self.assertEqual(headers["x-content-type-options"],"nosniff")
        self.assertEqual(headers["content-security-policy"],{k.lower():v for k,v in page_headers.items()}["content-security-policy"])
        self.assertEqual(self.get("/favicon.ico",method="HEAD")[::2],(200,b""))
        self.assertEqual({k.lower():v for k,v in self.get("/api/projects")[1].items()}["cache-control"],"no-store")
