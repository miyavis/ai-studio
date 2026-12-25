"""Analyze the current approved local song; review/apply suggestions, never approve."""
from __future__ import annotations

from contextlib import ExitStack
from copy import deepcopy
import json
import os
from pathlib import Path
import stat
import tempfile

from ai_studio.core.asset_tasks.ledger import storage
from ai_studio.core.music import selected_track
from ai_studio.core.music_timeline import compile_timeline, is_music_timeline
from ai_studio.core.music_timeline.evidence import _project_root, _raw_project, _project
from ai_studio.core.music_timeline.model import _captions, _intervals, _markers, _seconds, _ticks

from .analysis import capabilities, propose


BASE = "output/music_analysis"
FIELDS = ("sections", "markers", "phrases", "captions")
_MAX_RECORD = 2 << 20
_MAX_DRAFTS = 128


def _context(value):
    root = _project_root(value)
    raw = _raw_project(root)
    project = _project(raw)
    if not is_music_timeline(project):
        raise ValueError("仅分析已启用音乐分镜的 MV 项目")
    track = selected_track(root)
    if _raw_project(root) != raw:
        raise ValueError("分析读取时项目已改变")
    return root, raw, project, track


def _field(project, name):
    prod = project["production"]
    target = prod.get("flow") if name == "sections" else prod["timeline"]
    if not isinstance(target, dict):
        raise ValueError("需要初始化导演台音乐流程后再分析")
    data = target.get(name, [])
    if not isinstance(data, list):
        raise ValueError(f"{name} 现有手工内容不是列表")
    return data


def _guard(root, raw, track, external=None):
    if external:
        external()
    if _raw_project(root) != raw or selected_track(root) != track:
        raise ValueError("工程修订或当前音乐定稿已变化，请重新分析")


def _ids(root):
    directory = storage.directory(root, BASE + "/drafts")
    if not directory.exists():
        return []
    result = []
    with os.scandir(directory) as entries:
        for index, entry in enumerate(entries):
            if index >= _MAX_DRAFTS or not entry.is_file(follow_symlinks=False) or not entry.name.endswith(".json"):
                raise ValueError("分析草稿目录损坏或超过 128 项")
            result.append(storage.ident(entry.name[:-5], 64, "analysis_id"))
    return sorted(result)


def _path(ident):
    return BASE + "/drafts/" + storage.ident(ident, 64, "analysis_id") + ".json"


def _read(root, ident):
    rel = _path(ident)
    path = storage.checked(root, rel)
    if path.stat().st_nlink != 1:
        raise ValueError("分析草稿不是独立文件")
    row = storage.document(root, rel)
    if row.get("analysis_id") != ident or storage.sha(storage.encoded({k: v for k, v in row.items() if k != "analysis_id"})) != ident:
        raise ValueError("分析草稿摘要不一致")
    return row


def _validate_proposal(proposed, track):
    if not isinstance(proposed, dict) or set(proposed) != set(FIELDS):
        raise ValueError("分析草稿字段无效")
    total = _seconds(track["duration"], "音轨长度", positive=True)
    frames = _ticks(total, 24)
    _intervals(proposed["sections"], "分析段落", 24, frames, cover=True)
    _intervals(proposed["phrases"], "分析乐句", 24, frames)
    _markers(proposed["markers"], 24, frames, total)
    _captions(proposed["captions"], total)


def analyze(project_dir, *, transcript=None, local_asr_model=None, expected_revision=None, guard=None):
    root, raw, project, track = _context(project_dir)
    revision = storage.sha(raw)
    if expected_revision is not None and expected_revision != revision:
        raise ValueError("要分析的工程版本已过期")
    preserved = [name for name in FIELDS if _field(project, name)]
    _guard(root, raw, track, guard)
    result = propose(root, project, track, transcript=transcript, local_asr_model=local_asr_model)
    _validate_proposal(result["proposed"], track)
    record = {"schema_version": 1, "status": "draft", "project_revision": revision, "audio": track,
              "preserved_fields": preserved, **result}
    ident = storage.sha(storage.encoded(record))
    record["analysis_id"] = ident
    encoded = storage.encoded(record)
    if len(encoded) > _MAX_RECORD:
        raise ValueError("分析草稿超过 2 MiB，先拆分")
    with storage.claim(root, BASE, create=True) as acquired:
        if not acquired:
            raise ValueError("有其他分析操作进行中")
        ids = _ids(root)
        if ident not in ids and len(ids) >= _MAX_DRAFTS:
            raise ValueError("已达到分析草稿上限，请人工归档历史")
        storage.publish(root, _path(ident), encoded, guard=lambda: _guard(root, raw, track, guard))
    return record


def analysis_status(project_dir):
    caps = capabilities()
    try:
        root = _project_root(project_dir)
        if not is_music_timeline(_project(_raw_project(root))):
            return {"status": "disabled", "analyses": [], "capabilities": caps}
        root, raw, _, track = _context(root)
        revision = storage.sha(raw)
        rows = []
        # Current state only; historical drafts remain on disk. Bounded read.
        for ident in _ids(root):
            row = _read(root, ident)
            if row.get("project_revision") == revision and row.get("audio") == track:
                rows.append(row)
        _guard(root, raw, track)
        return {"status": "ready" if rows else "empty", "analyses": rows, "capabilities": caps}
    except (OSError, ValueError, RuntimeError) as exc:
        return {"status": "blocked", "analyses": [], "capabilities": caps, "reason": str(exc)}


def read_analysis(project_dir, analysis_id):
    root, raw, _, track = _context(project_dir)
    doc = _read(root, analysis_id)
    if doc.get("project_revision") != storage.sha(raw) or doc.get("audio") != track:
        raise ValueError("分析草稿来自过期工程或旧定稿")
    _guard(root, raw, track)
    return doc


def _replace(root, raw, proposed, revision, guard):
    data = (json.dumps(proposed, ensure_ascii=False, indent=2, allow_nan=False) + "\n").encode("utf-8")
    if raw.startswith(b"\xef\xbb\xbf"):
        data = b"\xef\xbb\xbf" + data
    if len(data) > (4 << 20):
        raise ValueError("编辑后的项目超过当前音乐工程大小限制")
    current = storage.checked(root, "project.json")
    if current.stat().st_nlink != 1:
        raise ValueError("项目文件不得是硬链接")
    state = storage.version(root, "project.json")
    def valid():
        guard()
        if state != storage.version(root, "project.json"):
            raise ValueError("工程文件已被替换")
    backup = BASE + f"/backups/{revision}.project.json"
    storage.publish(root, backup, raw, guard=valid)
    temp = None
    try:
        with tempfile.NamedTemporaryFile(dir=root, prefix=".analysis-project-", delete=False) as handle:
            temp = Path(handle.name)
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        temp.chmod(stat.S_IMODE(current.stat().st_mode))
        temp_rel = temp.relative_to(root).as_posix()
        temp_state = storage.version(root, temp_rel)
        valid()
        if storage.version(root, temp_rel) != temp_state:
            raise ValueError("工程修改暂存文件已变化")
        os.replace(temp, current)
    finally:
        if temp is not None:
            temp.unlink(missing_ok=True)
    if _raw_project(root) != data:
        raise ValueError("工程修改后检测到并发变更，原始备份仍保留")
    return storage.sha(data), backup


def apply_analysis(project_dir, analysis_id, expected_revision, *, fields=None, _project_claim_held=False):
    root = _project_root(project_dir)
    with ExitStack() as stack:
        bases = ["output/music", BASE]
        if not _project_claim_held:
            bases = ["output/workbench/jobs", "output/asset_tasks/registry"] + bases
        for base in bases:
            if not stack.enter_context(storage.claim(root, base, create=True)):
                raise ValueError("工程或音轨正在更改，请刷新后再应用")
        _, raw, project, track = _context(root)
        revision = storage.sha(raw)
        if expected_revision != revision:
            raise ValueError("当前工程修订与待应用分析不一致")
        doc = _read(root, analysis_id)
        if doc.get("project_revision") != revision or doc.get("audio") != track:
            raise ValueError("分析草稿与当前工程或定稿不匹配，不复用旧分析")
        proposed = doc["proposed"]
        _validate_proposal(proposed, track)
        if fields is None:
            choices = [name for name in FIELDS if not _field(project, name) and proposed[name]]
        else:
            if (not isinstance(fields, (tuple, list)) or not fields or
                    not all(isinstance(f, str) and f in FIELDS for f in fields) or len(set(fields)) != len(fields)):
                raise ValueError("仅能明确选择段落/标记/乐句/字幕四类字段")
            choices = list(fields)
            if any(_field(project, f) for f in choices):
                raise ValueError("不会覆盖已有手工分镜标注；请在工作台逐项人工合并")
            if any(not proposed[f] for f in choices):
                raise ValueError("所选分析字段没有实际测量或识别建议")
        if not choices:
            _guard(root, raw, track)
            return {"status": "unchanged", "changed": False, "project_revision": revision, "applied_fields": []}
        update = deepcopy(project)
        for name in choices:
            target = update["production"]["flow" if name == "sections" else "timeline"]
            target[name] = deepcopy(proposed[name])
        # A draft may precede cut authoring and deliberately be incomplete.
        # Surface compile errors instead of pretending the applied draft ready.
        try:
            compile_timeline(update, track)
            readiness = {"status": "needs_approval"}
        except ValueError as exc:
            readiness = {"status": "draft_needs_editorial_work", "reason": str(exc)}
        current, backup = _replace(root, raw, update, revision, lambda: _guard(root, raw, track))
        return {"status": "updated", "changed": True, "project_revision": current, "project_backup": backup,
                "applied_fields": choices, "timeline_status": readiness["status"],
                **({"timeline_reason": readiness["reason"]} if "reason" in readiness else {})}


__all__ = ["analysis_status", "analyze", "apply_analysis", "capabilities", "read_analysis"]
