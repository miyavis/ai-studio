"""The live Workbench is observation-only; legacy adapters are never loaded by it."""
from pathlib import Path
import subprocess
import sys
import unittest


class WorkbenchReadOnlyBoundary(unittest.TestCase):
    def test_runtime_bootstrap_has_no_mutating_job_adapter(self):
        # Fresh process: other tests deliberately load private legacy adapters.
        # The UI must read an old uncertain receipt without acquiring authority
        # to dispatch a new job or import the historic action dispatcher.
        code = r'''
import hashlib
import importlib.util
import json
from pathlib import Path
import sys
import tempfile
from ai_studio.core.asset_tasks.ledger import storage
from ai_studio.web.app import create_app
import socket
import threading
import time
from urllib.request import Request, build_opener, ProxyHandler
from urllib.error import HTTPError
import uvicorn

with tempfile.TemporaryDirectory() as tmp:
    root = Path(tmp).resolve()
    project = root / 'mv' / 'example'
    project.mkdir(parents=True)
    raw = b'{"kind":"mv","shots":[]}'
    (project / 'project.json').write_bytes(raw)
    action = {'type':'quality_render_images', 'mode':'mv',
              'revision':hashlib.sha256(raw).hexdigest(), 'state_revision':'a'*64}
    start = {'job_id':'f'*32, 'type':action['type'], 'action':action,
             'started_at':'2026-01-01T00:00:00+00:00'}
    records = project / 'output' / 'workbench' / 'jobs' / start['job_id']
    records.mkdir(parents=True)
    (records / 'started.json').write_bytes(storage.encoded(start))
    before = {str(p.relative_to(project)):p.read_bytes()
              for p in project.rglob('*') if p.is_file()}
    app = create_app(root)
    assert not hasattr(app.state, 'jobs'), 'live app exposes the old write-capable manager'
    # Real loopback HTTP, no extra client test dependency.
    socket_ = socket.socket()
    socket_.bind(('127.0.0.1',0))
    port = socket_.getsockname()[1]
    server = uvicorn.Server(uvicorn.Config(app, host='127.0.0.1',
                                            port=port, log_level='error', lifespan='off'))
    thread = threading.Thread(target=server.run, kwargs={'sockets':[socket_]}, daemon=True)
    thread.start()
    try:
        until = time.monotonic() + 5
        while not server.started and time.monotonic() < until:
            time.sleep(.02)
        assert server.started, 'localhost workbench did not start'
        base = f'http://127.0.0.1:{port}'
        client = build_opener(ProxyHandler({}))
        def request(path, body=None, headers=None):
            try:
                req = Request(base + path, data=json.dumps(body).encode() if body is not None else None,
                              headers=headers or {})
                with client.open(req, timeout=5) as response:
                    return response.status, json.load(response)
            except HTTPError as exc:
                return exc.code, json.load(exc)
        code, data = request('/api/session')
        assert code == 404, data
        code, data = request('/api/jobs?project=mv/example')
        assert code == 200, data
        row, = data['jobs']
        assert row['job_id'] == start['job_id'] and row['state'] == 'uncertain', row
        for endpoint in ('/api/action','/api/jobs'):
            for headers in ({}, {'Origin':base,'Content-Type':'application/json',
                                 'X-Studio-Token':'former-session-token'}):
                code, data = request(endpoint + '?project=mv/example',action,headers)
                assert code == 405 and data['status'] == 'blocked', data
        for headers in ({'Host':'attacker.invalid'}, {'Origin':'http://attacker.invalid'},
                        {'Sec-Fetch-Site':'cross-site'}):
            code, data = request('/api/jobs?project=mv/example',headers=headers)
            assert code == 403 and data['status'] == 'blocked', data
    finally:
        server.should_exit = True
        thread.join(timeout=5)
        socket_.close()
    after = {str(p.relative_to(project)):p.read_bytes()
             for p in project.rglob('*') if p.is_file() and p.name != 'claim.lock'}
    assert before == after, 'observation changed historical receipt files'
    # A previous checkout can leave a namespace directory containing only __pycache__.
    for retired in ('ai_studio.web.actions', 'ai_studio.web.jobs'):
        spec = importlib.util.find_spec(retired)
        assert spec is None or spec.loader is None, f'retired package still executable: {retired}'
    assert 'ai_studio.web.actions.service' not in sys.modules
    assert 'ai_studio.web.actions.legacy' not in sys.modules
    assert 'ai_studio.web.jobs.legacy' not in sys.modules
'''
        result = subprocess.run([sys.executable, '-c', code], cwd=Path(__file__).resolve().parents[2],
                                encoding='utf-8', capture_output=True, timeout=45)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
