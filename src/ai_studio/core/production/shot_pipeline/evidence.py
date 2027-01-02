"""Validate project paths, hashed documents, approval-guarded clients and immutable attempts."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path, PureWindowsPath
import re
import stat
import tempfile


_REPARSE = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)


class Blocked(ValueError):
    """A user-actionable checkpoint that must not lead to rendering."""


def _bytes(value):
    return (json.dumps(value, ensure_ascii=False, sort_keys=True, allow_nan=False,
                       separators=(',', ':')) + '\n').encode('utf-8')


def _sha(data):
    return hashlib.sha256(data).hexdigest()


def _file_sha(path):
    with path.open('rb') as f:
        digest = hashlib.sha256()
        for block in iter(lambda: f.read(1024 * 1024), b''):
            digest.update(block)
        return digest.hexdigest()


def _path(root, relative):
    win = PureWindowsPath(relative)
    if (not isinstance(relative, str) or win.anchor or not win.parts or '..' in win.parts
            or '\x00' in relative or any(':' in part for part in win.parts)):
        raise Blocked('路径必须是工程内的相对路径')
    current = root
    for part in win.parts:
        current = current / part
        try:
            info = current.lstat()
        except FileNotFoundError:
            continue
        if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & _REPARSE:
            raise Blocked('不接受符号链接或重解析点: ' + str(relative))
    return current


def _new(path, data):
    """Publish a complete immutable file; never replace an existing one."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as stream:
        tmp = Path(stream.name)
        try:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        except BaseException:
            tmp.unlink(missing_ok=True)
            raise
    try:
        try:
            os.link(tmp, path)
        except FileExistsError:
            if path.is_symlink() or not path.is_file() or path.read_bytes() != data:
                raise Blocked('已冻结的记录内容不符: ' + path.name)
    finally:
        tmp.unlink(missing_ok=True)


def _id(value, length, label):
    if not isinstance(value, str) or not re.fullmatch('[a-f0-9]{%d}' % length, value):
        raise Blocked(f'{label} 必须是完整的 {length} 位小写十六进制 ID')
    return value


def _shot_id(sid):
    if type(sid) is not int or sid < 1:
        raise Blocked('shot_id 必须为正整数')
    return sid


def _attempt_dir(root, pid, sid):
    return _path(root, f'output/production/attempts/{_id(pid, 64, "plan_id")}/{_shot_id(sid)}')


def _receipts(root, pid, sid):
    folder = _attempt_dir(root, pid, sid)
    receipts = []
    if not folder.is_dir():
        return receipts
    for p in sorted(folder.iterdir()):
        aid = _id(p.name, 32, 'attempt_id')
        start = _path(root, (p/'started.json').relative_to(root).as_posix())
        if not start.is_file():
            raise Blocked('尝试记录缺失：' + aid)
        initial = json.loads(start.read_text(encoding='utf-8'))
        if not isinstance(initial, dict) or (initial.get('plan_id'), initial.get('shot_id'), initial.get('attempt_id')) != (pid, sid, aid):
            raise Blocked('尝试标识与路径不符')
        end = _path(root, (p/'result.json').relative_to(root).as_posix())
        if end.exists():
            stored = json.loads(end.read_text(encoding='utf-8'))
            data = stored['receipt']
            if not isinstance(data, dict) or _sha(_bytes(data)) != stored['sha256'] or any(data.get(k) != v for k,v in initial.items() if k != 'status'):
                raise Blocked('尝试结果损坏：' + aid)
            from ..durable import validate_terminal
            validate_terminal(root,p.relative_to(root).as_posix(),initial,data,is_shot=True)
        else:
            from ..durable import unresolved
            data = unresolved(root, p.relative_to(root).as_posix(), initial)
        if data.get('status') == 'rendered':
            artifact = data.get('artifact')
            if not isinstance(artifact, dict):
                raise Blocked('成功尝试缺少候选文件')
            _candidate_path(root, data['shot_id'], data.get('render_id'), artifact)
        receipts.append(data)
    return sorted(receipts, key=lambda r: (r['started_ns'], r['attempt_id']))


def _candidate_path(root, sid, rid, artifact):
    _id(rid, 32, 'render_id')
    path = _path(root, artifact['path'])
    directory = _path(root, f'output/production/candidates/{_shot_id(sid)}/{rid}')
    if path.parent != directory or path.stem != 'candidate':
        raise Blocked('候选路径与不可变渲染记录不符')
    return path


def _artifact(root, record):
    try:
        path = _path(root, record['path'])
        path.stat()
        if not path.is_file() or _file_sha(path) != record.get('sha256'):
            raise Blocked('候选文件缺失或摘要不匹配，请检查原始产物')
    except PermissionError as exc:
        raise Blocked('候选文件权限不足，请先恢复项目访问权限，不要重新生成视频') from exc
    except FileNotFoundError as exc:
        raise Blocked('候选文件缺失或摘要不匹配，请检查原始产物') from exc
    return path


class _ApprovedClient:
    """Recheck approval at the side-effect boundaries, including after live preflight."""
    def __init__(self, client, validate):
        self._client = client
        self._validate = validate
        self._validated_upload = False

    def capabilities(self):
        return self._client.capabilities()

    def upload_image(self, path):
        if not self._validated_upload:
            self._validate()
            self._validated_upload = True
        return self._client.upload_image(path)

    def submit(self, graph):
        self._validate()
        return self._client.submit(graph)

    def wait(self, job):
        return self._client.wait(job)

    def read_output(self, entry):
        return self._client.read_output(entry)
