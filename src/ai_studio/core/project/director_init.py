"""Explicit, local-only director project migration and reviewed workflow bootstrap."""
from __future__ import annotations

import copy
import json
import os
from pathlib import Path
from ai_studio.paths import REPO_ROOT
import stat
import tempfile

from ai_studio.core.asset_tasks.ledger import storage
from .director_workflows import still_registrations

_BASE = REPO_ROOT
_PROJECT_LIMIT = 8 << 20
_GRAPH_LIMIT = 2 << 20
_PROJECT_CLAIM = "output/workbench/jobs"  # Same cooperative lock as the Web jobs/actions.
_REGISTRY_CLAIM = "output/asset_tasks/registry"
_VIDEO_ID = "h3-director-i2v"
_FL2VA_ID = "h3-director-fl2va"
_PIKA_ID = "pika-dialogue-take"
_BACKUP_DIR = _REGISTRY_CLAIM + "/backups"


def _reject_nested(root, rel):
    """Never install under another authored project, even if the path is lexical."""
    parts = storage.relative(rel).split("/")
    current = root
    for part in parts[:-1]:
        current /= part
        try:
            (current / "project.json").lstat()
        except FileNotFoundError:
            continue
        storage.fail(False, "路径属于另一个嵌套工程: " + rel)


def _single(root, rel):
    """Accept a missing leaf or a single-link regular file, never a reparse path."""
    path = storage.checked(root, rel)
    _reject_nested(root, rel)
    try:
        info = path.lstat()
    except FileNotFoundError:
        return path, None
    storage.fail(info.st_nlink == 1, "不接受硬链接文件: " + rel)
    return path, info


def _read(root, rel, limit):
    _, info = _single(root, rel)
    storage.fail(info is not None, "文件不存在: " + rel)
    version = storage.version(root, rel)
    raw = storage.bounded(root, rel, limit)
    _, final = _single(root, rel)
    storage.fail(final is not None and version == storage.version(root, rel),
                 "文件在读取期间改变: " + rel)
    return raw


def _parse(raw):
    def reject_constant(value):
        raise ValueError("project.json 包含无效数值: " + value)

    project = json.loads(raw.decode("utf-8-sig"), object_pairs_hook=storage._unique,
                         parse_constant=reject_constant)
    storage.fail(isinstance(project, dict), "project.json 必须是对象")
    # Also fail for overflowed floats, not just NaN/Infinity JSON spellings.
    json.dumps(project, allow_nan=False)
    return project


def _field(parent, key, *, enable=False):
    # A legacy explicit False is a valid opt-out, and init specifically changes
    # that opt-out. Other malformed or ambiguous types must be corrected by hand.
    if key not in parent or (enable and parent[key] is False):
        parent[key] = {}
    value = parent[key]
    storage.fail(isinstance(value, dict), f"{key} 必须是对象，不能自动覆盖")
    if enable:
        value["enabled"] = True
    return value


def _initial_production(project, kind):
    proposed = copy.deepcopy(project)
    prod = _field(proposed, "production", enable=True)
    storage.fail(prod.get("kind", kind) == kind,
                 "工程声明的 production.kind 不同，不能自动更改项目类型")
    # Top-level legacy type is preserved; reject a contradictory authored type.
    existing_kind = project.get("production_kind", kind)
    storage.fail(existing_kind == kind or (kind == "comic" and existing_kind == "animation"),
                 "工程声明的 production_kind 与选择类型不一致")
    prod["kind"] = kind
    director = _field(prod, "director")
    director.setdefault("schema_version", 1)
    director.setdefault("phase", "stills")
    # Freeze the actual prior backend choice into the new director. Explicit
    # user configuration wins; a missing backend inherits the current local
    # settings. No silent fallback when endpoints or models are unavailable.
    from ai_studio.core.comfy.client import CFG
    from ai_studio.core.comfy.h3_backend import select_h3_backend, select_mv_backend
    _, mode = (select_mv_backend(project, CFG) if kind == "mv" else select_h3_backend(project, CFG))
    selected = {"i2va": _VIDEO_ID, "fl2va": _FL2VA_ID, "pika_ref2va": _PIKA_ID}[mode]
    director.setdefault("video_workflow", selected)
    if project.get("h3_backend") or "mv_frame_mode" in project:
        storage.fail(director["video_workflow"] == selected,
                     "显式旧 H3 后端或首尾帧设置与导演视频路线冲突，需人工更正")
    storage.fail(type(director["schema_version"]) is int and director["schema_version"] == 1
                 and director["phase"] in ("stills", "video")
                 and isinstance(director["video_workflow"], str) and director["video_workflow"],
                 "未知的 production.director 版本、阶段或视频路线，拒绝覆盖")
    # Chosen editor output size is *not* silently changed. Native generation
    # size and delivery size are separate. The default still canvas is directly
    # compatible with the pinned H3 route, so no approved still needs resizing.
    default = (864, 480) if kind == "mv" else (480, 864)
    size = default
    prod.setdefault("width", size[0])
    prod.setdefault("height", size[1])
    prod.setdefault("fps", project.get("fps", 24))
    assets = _field(prod, "asset_tasks", enable=True)
    assets.setdefault("requirements", [])
    assets.setdefault("max_attempts", 3)
    flow = _field(prod, "flow", enable=True)
    mode = "mv" if kind == "mv" else "animation"
    storage.fail(flow.get("mode", mode) == mode, "已有 flow.mode 与工程类型冲突")
    flow["mode"] = mode
    if kind == "mv":
        flow.setdefault("sections", [])
        timeline = _field(prod, "timeline")
        storage.fail(timeline.get("mode", "music") == "music",
                     "已有 timeline.mode 需人工转换，不能自动覆盖")
        timeline["mode"] = "music"
        for key in ("markers", "phrases", "captions"):
            timeline.setdefault(key, [])
    # No synthetic scenes, cast, lyrics, cue boundaries, files or approvals.
    # Existing authored routes are preserved; missing default is explicitly Z.
    _field(prod, "routes").setdefault("default", "zimage-still")
    return proposed


def _registrations():
    from ai_studio.core.production.director_video import registration, fl2va_registration
    workflows = still_registrations()
    workflows[_VIDEO_ID] = registration()
    workflows[_FL2VA_ID] = fl2va_registration()
    return workflows


def _bundle_bytes(recipe):
    rel = storage.relative(recipe["path"])
    parts = rel.split("/")
    storage.fail(len(parts) == 2 and parts[0] == "workflows" and parts[1].endswith(".json"),
                 "无效的内置工作流路径")
    kind = recipe["output"]["media_type"]
    storage.fail(kind in ("image", "video"), "内置工作流仅支持视觉")
    path = f"workflows/{kind}/{parts[1]}"
    data = _read(_BASE, path, _GRAPH_LIMIT)
    pin = storage.ident(recipe["sha256"], 64, "bundled workflow SHA-256")
    # Git on Windows can use CRLF in a checkout. Only normalize shipped text
    # when that yields its independently reviewed LF digest; never normalize
    # an existing user-authored workflow file or silently accept a changed graph.
    if storage.sha(data) != pin:
        data = data.replace(b"\r\n", b"\n")
    storage.fail(storage.sha(data) == pin, "内置工作流已改变，拒绝安装: " + path)
    return rel, data


def _register(root, proposed):
    registry = _field(proposed["production"], "workflows")
    bundled = {}
    for name, recipe in sorted(_registrations().items()):
        if name in registry:
            storage.fail(registry[name] == recipe,
                         "已有工作流 ID 与内置版本冲突，保留原配置、需人工改名: " + name)
        else:
            registry[name] = recipe
        rel, data = _bundle_bytes(recipe)
        if rel in bundled:
            storage.fail(bundled[rel] == data, "内置工作流路径冲突")
        bundled[rel] = data
    # Aliases and arbitrary author-added recipes are preserved, not installed
    # from arbitrary paths. The native director separately checks their actual graph.
    for rel, data in bundled.items():
        _destination(root, rel, data)
    return bundled


def _destination(root, rel, data):
    _, info = _single(root, rel)
    if info is None:
        return False
    storage.fail(_read(root, rel, _GRAPH_LIMIT) == data,
                 "同名工作流文件与内置版本不同，未覆盖: " + rel)
    return True


def _advisories(root, project):
    prod = project["production"]
    kind = prod["kind"]
    shots = project.get("shots")
    required = []
    notes = [
        "初始化只登记模板；未读取 GPU、未验证安装权重，不批准任何素材或成片。",
        "Z-Image 为新增默认静帧；krea-art 仅显式选用并核验其独立许可。",
        "Qwen-Image-2.1/Fun 仅在明确选择研究路线并设置 production.director.qwen_research_only:true 时可用；商业用途需单独授权；不自动回退。",
        "既有审批/素材文件保留；新导演阶段须使用当前计划、候选及人工审批证据。",
    ]
    if kind == "mv":
        required.append("确认歌曲并在音乐候选流程中定稿，绑定实际音轨、结构、切点与字幕；旧 song.* 不自动定稿。")
        if not prod["flow"].get("sections"):
            required.append("补全 production.flow.sections，使用定稿时间轴上的真实段落边界。")
        music = project.get("music")
        if (isinstance(music, dict) and music.get("source_file")) or prod["flow"].get("audio"):
            notes.append("保留现有 music.source_file / flow.audio；导入并定稿后人工核对两者与候选时间区间。")
    elif not prod["flow"].get("scenes") and (
            not isinstance(shots, list) or not shots or any(
                not isinstance(s, dict) or not s.get("scene_id") for s in shots)):
        required.append("补全 production.flow.scenes 或所有镜头的场次 ID；不得猜测场次。")
    if not isinstance(shots, list) or not shots:
        required.append("先编写 shots；不生成空工程的假分镜。")
    else:
        if kind == "comic" and any(isinstance(s, dict) and (
                s.get("narration") or s.get("speaker") or s.get("lip_sync") is True)
                and not (isinstance(s.get("production"), dict) and "dialogue" in s["production"])
                for s in shots):
            required.append("动画对白/演唱/旁白须补充 production.dialogue 的真实意图与批准音频。")
        if (project.get("character_ref_image") or project.get("character_anchor")
                or (root / "character_ref.png").exists()):
            if any(isinstance(s, dict) and s.get("no_anchor") is not True and not s.get("cast") for s in shots):
                required.append("旧全局定妆图/角色锚点保留但不会自动登记批准；为可见角色显式编写 cast 与批准参考素材或确认空镜。")
        if any(isinstance(s, dict) and (s.get("keyframe_end_t2i_prompt") or s.get("lip_sync") is True)
               for s in shots):
            notes.append("旧尾帧或口型意图保留；选择可验证的当前导演路线或补充批准音轨，不能静默降级。")
    if project.get("negative_prompt") or isinstance(shots, list) and any(
            isinstance(s, dict) and (s.get("negative_prompt") or
            isinstance(s.get("production"), dict) and s["production"].get("negative_prompt")) for s in shots):
        notes.append("保留旧负面词；CFG1 Turbo 路线不支持非空负面词，需人工改写或明确选择有效的路线。")
    video = prod["director"]["video_workflow"]
    notes.append("已明确选择导演视频路线：" + video + "；不自动换后端。")
    if video == _FL2VA_ID:
        required.append("每镜 FL2VA 须显式绑定不同于已选首帧的已批准尾帧路径与 SHA-256。")
    if prod["routes"].get("default") != "zimage-still":
        notes.append("保留原已登记的默认路线；请明确核验模型（尤其研究权重）及工作流，不自动改写。")
    return required, notes


def _plan(root, kind):
    raw = _read(root, "project.json", _PROJECT_LIMIT)
    project = _parse(raw)
    proposed = _initial_production(project, kind)
    bundled = _register(root, proposed)
    from ai_studio.core.production.director_phase import settings
    settings(proposed)
    storage.fail(proposed["production"]["director"]["phase"] != "video" or project == proposed,
                 "活动视频阶段的冻结证据不能在初始化时改写，请先显式 reopen")
    required, notes = _advisories(root, proposed)
    files = [{"path": rel, "sha256": storage.sha(data), "already_exists": _destination(root, rel, data)}
             for rel, data in sorted(bundled.items())]
    data = (json.dumps(proposed, ensure_ascii=False, indent=2, allow_nan=False) + "\n").encode("utf-8")
    if raw.startswith(b"\xef\xbb\xbf"):
        data = b"\xef\xbb\xbf" + data
    storage.fail(len(data) <= _PROJECT_LIMIT, "初始化后的 project.json 超出限额")
    revision = storage.sha(raw)
    storage.fail(_read(root, "project.json", _PROJECT_LIMIT) == raw,
                 "工程在预览期间发生变化，请重试")
    return raw, project, proposed, data, bundled, {
        "status": "preview", "kind": kind, "project_revision": revision,
        "changed": proposed != project or any(not f["already_exists"] for f in files),
        "files": files, "proposed_production": proposed["production"],
        "required_fields": required, "notes": notes,
    }


def _apply(root, kind, revision):
    for base in (_PROJECT_CLAIM, _REGISTRY_CLAIM):
        _single(root, base + "/claim.lock")
    with storage.claim(root, _PROJECT_CLAIM, create=True) as idle:
        storage.fail(idle, "已有工作台作业或修改，等待结束后再初始化")
        with storage.claim(root, _REGISTRY_CLAIM, create=True) as acquired:
            storage.fail(acquired, "另一工程登记正在运行，稍后重试")
            raw, project, proposed, data, files, report = _plan(root, kind)
            storage.fail(report["project_revision"] == revision,
                         "project.json 已变化，请重新预览")
            if not report["changed"]:
                return report | {"status": "unchanged"}
            original = storage.version(root, "project.json")
            def guard():
                storage.fail(_read(root, "project.json", _PROJECT_LIMIT) == raw
                             and storage.version(root, "project.json") == original,
                             "工程在初始化期间发生变化，拒绝覆盖")
            # Templates are immutable and are made available before changing the
            # project. An interrupted install leaves only unused, known pinned
            # graphs; retry can reuse them without replacing user files.
            for rel, content in sorted(files.items()):
                if not _destination(root, rel, content):
                    storage.publish(root, rel, content, guard=guard)
            def all_installed():
                guard()
                for rel, content in files.items():
                    storage.fail(_destination(root, rel, content), "已安装工作流不存在: " + rel)
            all_installed()
            # Report the state after immutable installation, not the initial
            # missing-file observations captured by the preview.
            report["files"] = [dict(f, already_exists=True) for f in report["files"]]
            if proposed == project:
                return report | {"status": "applied", "project_revision": revision}
            backup = f"{_BACKUP_DIR}/{revision}.project.json"
            _single(root, backup)
            storage.publish(root, backup, raw, guard=all_installed)
            temp = None
            try:
                original_path, info = _single(root, "project.json")
                with tempfile.NamedTemporaryFile(dir=root, prefix=".director-init-",
                                                 suffix=".tmp", delete=False) as stream:
                    temp = Path(stream.name)
                    stream.write(data)
                    stream.flush()
                    os.fsync(stream.fileno())
                temp.chmod(stat.S_IMODE(info.st_mode))
                staged = storage.version(root, temp.name)
                all_installed()
                storage.fail(_read(root, temp.name, _PROJECT_LIMIT) == data
                             and staged == storage.version(root, temp.name),
                             "初始化暂存文件发生变化")
                guard()
                os.replace(temp, original_path)
            finally:
                if temp is not None:
                    temp.unlink(missing_ok=True)
            storage.fail(_read(root, "project.json", _PROJECT_LIMIT) == data,
                         "初始化后检测到外部修改，请查看项目及备份")
            return report | {"status": "applied", "previous_revision": revision,
                             "project_revision": storage.sha(data), "project_backup": backup}


def initialize(project_dir, kind, *, project_revision=None):
    """Preview without writing; apply only to the exact previewed project SHA.

    All user data and existing approval receipts stay in the same project.
    Must be called while no independent project producer is running.
    """
    storage.fail(kind in ("mv", "comic"), "kind 必须是 mv 或 comic")
    path = Path(project_dir)
    if path.name == "project.json" and not path.is_dir():
        path = path.parent
    root = storage.root_path(path)
    *_, report = _plan(root, kind)
    if project_revision is None:
        return report
    storage.ident(project_revision, 64, "project revision")
    storage.fail(report["project_revision"] == project_revision,
                 "project.json 已变化，请重新预览")
    if not report["changed"]:
        return report | {"status": "unchanged"}
    return _apply(root, kind, project_revision)
