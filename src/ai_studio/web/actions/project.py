"""Revision checks and atomic author edits shared by Workbench actions."""
from __future__ import annotations

import json
import os
import stat
from pathlib import Path
import tempfile

from ai_studio.core.asset_tasks.ledger import storage

from ai_studio.web.reads import paths
from .boundary import checked_optional


PROJECT_LIMIT = 8 << 20
REGISTRY_CLAIM = 'output/asset_tasks/registry'
BACKUPS = REGISTRY_CLAIM + '/backups'


class ActionConflict(ValueError):
    """The caller's view is stale, or a cooperating writer is active."""


def project_bytes(root):
    with paths.stream(root, 'project.json', limit=PROJECT_LIMIT) as (handle, info):
        raw = handle.read(PROJECT_LIMIT + 1)
        storage.fail(len(raw) == info.st_size and paths._version(paths.checked(root, 'project.json')[1])
                     == paths._version(info), 'project.json 在读取期间发生变化')
        return raw


def assert_revision(root, revision):
    raw = project_bytes(root)
    if storage.sha(raw) != revision:
        raise ActionConflict('project.json 已变化，请刷新工程后重试')
    return raw


def parse_project(raw):
    try:
        data = json.loads(raw.decode('utf-8-sig'), object_pairs_hook=paths._unique,
                          parse_constant=paths._bad_constant, parse_float=paths._float)
        paths._validate_json(data)
    except (UnicodeError, RecursionError, ValueError) as exc:
        raise ValueError('project.json 结构无效') from exc
    storage.fail(isinstance(data, dict), 'project.json 必须是对象')
    return data


def write_project(root, project, proposed, raw, revision, *, before_replace=None):
    if project == proposed:
        assert_revision(root, revision)
        return {'status': 'unchanged', 'changed': False}

    data = (json.dumps(proposed, ensure_ascii=False, indent=2, allow_nan=False) + '\n').encode('utf-8')
    if raw.startswith(b'\xef\xbb\xbf'):
        data = b'\xef\xbb\xbf' + data
    storage.fail(len(data) <= PROJECT_LIMIT, '修改后的 project.json 超过大小限制')
    target = checked_optional(root, 'project.json')
    original_state = storage.version(root, 'project.json')
    mode = stat.S_IMODE(target.stat().st_mode)
    backup = f'{BACKUPS}/{revision}.project.json'

    def guard():
        assert_revision(root, revision)
        if storage.version(root, 'project.json') != original_state:
            raise ActionConflict('project.json 在修改期间被替换，请刷新工程后重试')

    checked_optional(root, backup)
    storage.publish(root, backup, raw, guard=guard)
    temp = None
    try:
        with tempfile.NamedTemporaryFile(dir=root, prefix='.workbench-project-', suffix='.tmp', delete=False) as fd:
            temp = Path(fd.name)
            fd.write(data)
            fd.flush()
            os.fsync(fd.fileno())
        temp.chmod(mode)
        checked_optional(root, temp.name)
        temp_state = storage.version(root, temp.name)
        guard()
        # Invalidate old decisions before publication, so even a crash or failed replace
        # only leads to re-review. Never keep apparently valid approvals for new inputs.
        if before_replace is not None:
            before_replace()
        guard()
        storage.fail(storage.version(root, temp.name) == temp_state, '暂存文件已变化')
        os.replace(temp, target)
    finally:
        if temp is not None:
            temp.unlink(missing_ok=True)
    try:
        current = project_bytes(root)
    except (OSError, ValueError) as exc:
        # The replace has already succeeded. Never label this as a validation
        # failure or encourage blind retries when the committed state is unknown.
        raise ActionConflict('已写入但无法核验当前文件，请刷新工程并查看备份后再操作') from exc
    if current != data:
        raise ActionConflict('修改后发现外部编辑，请查看当前文件和备份')
    return {'status': 'updated', 'changed': True, 'project_backup': backup}
