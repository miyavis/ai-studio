"""Read-only project browser, media inventory and existing review evidence."""

from __future__ import annotations

from collections import Counter
from contextlib import contextmanager
import hashlib
import json
from pathlib import Path
import re

from . import read_paths as paths

_ERRORS = (OSError, ValueError, RuntimeError, TypeError, KeyError, AttributeError, OverflowError)
_ABS_PATH = re.compile(r"""(?<![\w:/])(?:[A-Za-z]:[/\\]|[/\\]{2}|/(?![/\s]))|file://""", re.I)
_PRIVATE_FIELD = re.compile(
    r"^(?:api[-_]?key|access[-_]?token|refresh[-_]?token|secret|secret[-_]?key|token|"
    r"password|passwd|credentials?|authorization|headers|private[-_]?key)$", re.I)
_PROJECT_FIELDS = {
    "title", "name", "kind", "mode", "description", "synopsis", "theme", "style_suffix",
    "negative_prompt", "character_anchor", "character_ref_image", "music", "lyrics", "series",
    "episode", "scenes", "characters", "locked_comic", "visual_assets", "quality",
    "production", "production_kind", "shots", "compose",
}
_GROUPS = {
    "quality": [("output/review/quality", True)],
    "asset_tasks": [("output/asset_tasks", True)],
    "production": [("output/production", True)],
    "music": [("output/music", True)],
    "postprocess": [("output/postprocess", True)],
    "soundtrack": [("output/soundtrack", True)],
    "music_analysis": [("output/music_analysis", True)],
    "music_timeline": [("output/music_timeline", True)],
    "storyboard": [
        ("output/storyboard", True), ("output/review/storyboards", True),
        ("output/镜头时长.json", False), ("keyframes", True), ("character_ref.png", False),
        ("output/review/images", True), ("output/review/tails", True), ("output/review/videos", True),
    ],
}


def _project_root(project: Path) -> Path:
    root = paths.root_dir(project)
    paths.checked(root, "project.json")
    return root


def _project_id(project_id: str) -> str:
    result = paths.relative(project_id)
    parts = result.split("/")
    if (len(parts) == 2 and parts[0] in {"mv", "comic"}) or (len(parts) == 3 and parts[0] == "comic"):
        if all(not part.startswith((".", "_")) for part in parts[1:]):
            return result
    raise paths.ReadBoundary("不是工作台支持的 MV／漫剧工程路径")


def resolve_project(root: Path, project_id: str) -> Path:
    """Return an existing, unredirected project directory under configured projects root."""
    projects = paths.root_dir(root)
    project, _ = paths.checked(projects, _project_id(project_id), directory=True)
    paths.checked(project, "project.json")
    return project


def load_project(project: Path) -> tuple[dict, str]:
    return paths.document(_project_root(project), "project.json")


def _title(data, fallback):
    for key in ("title", "name"):
        value = data.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()[:256]
    return fallback


def _kind(root, data):
    if root.parent.name == "mv":
        return "mv"
    if root.parent.name == "comic" or root.parent.parent.name == "comic":
        return "comic"
    settings = data.get("production")
    value = settings.get("kind") if isinstance(settings, dict) else None
    if value is None:
        value = data.get("production_kind") or data.get("kind") or data.get("mode")
    return {"mv": "mv", "comic": "comic", "animation": "comic"}.get(str(value), "unknown")


def discover_projects(root: Path) -> list[dict]:
    try:
        projects = paths.root_dir(root)
    except FileNotFoundError:
        return []
    seen = 0
    total_bytes = 0
    results = []
    for kind in ("mv", "comic"):
        try:
            group, _ = paths.checked(projects, kind, directory=True)
            families = paths.children(group, limit=2048)
        except FileNotFoundError:
            continue
        except paths.ReadBoundary:
            continue
        for family in families:
            try:
                name = _project_id(kind + "/" + family.name)
                paths.checked(projects, name, directory=True)
            except (OSError, paths.ReadBoundary):
                continue
            options = [name]
            if kind == "comic":
                try:
                    options += [name + "/" + ep.name for ep in paths.children(family, limit=1024)]
                except (OSError, paths.ReadBoundary):
                    pass
            for project_id in options:
                seen += 1
                if seen > 5000 or len(results) >= 512:
                    return sorted(results, key=lambda row: row["id"])
                try:
                    directory = resolve_project(projects, project_id)
                except (OSError, paths.ReadBoundary):
                    continue
                try:
                    _, info = paths.checked(directory, "project.json")
                    if info.st_size <= paths.JSON_LIMIT:
                        total_bytes += info.st_size
                    if total_bytes > 64 << 20:
                        return sorted(results, key=lambda row: row["id"])
                    data, sha = load_project(directory)
                    title, status = _title(data, directory.name), "ready"
                except (OSError, paths.ReadBoundary):
                    title, sha, status = directory.name, None, "invalid"
                results.append({"id": project_id, "title": _scrub(title, directory),
                                "kind": kind, "revision": sha, "status": status})
    return sorted(results, key=lambda row: row["id"])


def _scrub(value, root, field=None):
    """Never forward internal absolute paths, even inside core exception messages."""
    if isinstance(value, Path):
        value = str(value)
    if isinstance(value, str):
        if value in {str(root), root.as_posix()}:
            return "."
        for prefix in {str(root), root.as_posix()}:
            if value.startswith((prefix + "/", prefix + "\\")):
                try:
                    return paths.relative(value[len(prefix) + 1:], authored=True)
                except paths.ReadBoundary:
                    return "[本地路径已隐藏]"
        if _ABS_PATH.search(value):
            return "[本地路径已隐藏]"
        if field and ("path" in field or field in paths._AUTHOR_PATH_KEYS or field in {"image", "audio"}) and "\\" in value:
            try:
                return paths.relative(value, authored=True)
            except paths.ReadBoundary:
                return "[本地路径已隐藏]"
        return value
    if isinstance(value, dict):
        return {
            _scrub(key, root): _scrub(child, root, key)
            for key, child in value.items()
            if isinstance(key, str) and not _PRIVATE_FIELD.fullmatch(key) and not _ABS_PATH.search(key)
        }
    if isinstance(value, (list, tuple)):
        return [_scrub(child, root, field) for child in value]
    return value


def _declared(project):
    # Only recognized project contexts can authorize media; an arbitrary JSON plugin
    # payload with a 'path' property is not permission to serve unrelated material.
    public = {key: value for key, value in project.items() if key in _PROJECT_FIELDS}
    return set(paths.author_paths(public))


def _observed(root, project, revision):
    groups = dict(_GROUPS)
    authored = _declared(project)
    groups["authored"] = [(rel, False) for rel in sorted(authored)][:4096]
    groups["editorial"] = [("output/tts", True), ("output/previs", True), ("output/director", True)]
    states, problems = {}, {}
    try:
        folder, _ = paths.checked(root, "output", directory=True)
        groups["editorial"] += [
            (entry.relative_to(root).as_posix(), False) for entry in paths.children(folder, limit=2048)
            if entry.name.startswith("song.")
        ]
    except FileNotFoundError:
        pass
    except _ERRORS:
        problems["editorial"] = "输出的旧版视频输入不可安全检查"
    for key, sources in groups.items():
        try:
            if key == "authored" and len(authored) > 4096:
                raise paths.ReadBoundary("工程声明的输入路径超过工作台上限")
            states[key] = paths.check_evidence(root, sources)
        except _ERRORS as exc:
            # Error text from system exceptions can contain full absolute paths.
            problems[key] = str(exc) if isinstance(exc, paths.ReadBoundary) else type(exc).__name__
            states[key] = [["unavailable", problems[key]]]
    # The legacy quality reader falls back to repository-relative input or will
    # accept an absolute reference. Do not invoke it with either in the web view.
    legacy = [project.get("character_ref_image")]
    shots = project.get("shots")
    if isinstance(shots, list):
        legacy.extend(shot.get("visual_ref_image") for shot in shots if isinstance(shot, dict))
    for item in legacy:
        if not item:
            continue
        try:
            rel = paths.relative(item, authored=True)
            path, _ = paths.checked(root, rel)
            if path != root / item:
                raise paths.ReadBoundary("旧版参考图需使用本机可识别的工程内相对路径")
        except _ERRORS:
            problems["legacy_refs"] = "旧版参考图缺失或不在允许的工程范围，未读取外部参考"
            break
    size = json.dumps([revision, states, problems], sort_keys=True, ensure_ascii=True, separators=(",", ":"))
    return hashlib.sha256(size.encode("ascii")).hexdigest(), problems


def state_revision(project: Path) -> str:
    """Observe project bytes and existing evidence metadata, without hashing media or planning."""
    root = _project_root(project)
    data, revision = paths.document(root, "project.json")
    return _observed(root, data, revision)[0]


def _combined_revision(state, media):
    return hashlib.sha256(f"{state}:{media}".encode("ascii")).hexdigest()


def observation_revision(project: Path) -> str:
    """Observe both workflow evidence and browsable media without decoding media."""
    root = _project_root(project)
    data, revision = paths.document(root, "project.json")
    state = _observed(root, data, revision)[0]
    _, _, media = paths.observe_media(root, _declared(data))
    return _combined_revision(state, media)


@contextmanager
def open_media(project: Path, relative: str, *, expected_sha256=None):
    """Open a verified allowlisted media stream and stat result without path re-opening."""
    root = _project_root(project)
    data, _ = paths.document(root, "project.json")
    from .read_music import is_candidate_path, permit_candidate_media

    declared = _declared(data)
    if is_candidate_path(relative):
        permit_candidate_media(root, relative, expected_sha256)
        declared = declared | {relative}
    from .read_soundtrack import is_soundtrack_media, permit_soundtrack_media
    if is_soundtrack_media(relative):
        permit_soundtrack_media(root, relative, expected_sha256)
        declared = declared | {relative}
    with paths.open_media_file(root, relative, declared) as result:
        yield result


def resolve_media(project: Path, relative: str) -> Path:
    with open_media(project, relative):
        return Path(project).absolute().joinpath(*relative.split("/"))


def _role(rel):
    if rel.startswith("output/review/quality/"):
        return "quality_candidate"
    if rel.startswith("output/asset_tasks/"):
        return "asset_candidate"
    if rel.startswith("output/production/candidates/"):
        return "production_candidate"
    if rel.startswith(("output/storyboard/", "output/review/storyboards/")):
        return "storyboard"
    if rel.startswith("output/soundtrack/"):
        return "soundtrack"
    if rel.startswith("output/tts/"):
        return "voice"
    if rel.startswith("keyframes/"):
        return "keyframe"
    if rel.startswith("output/"):
        return "output"
    return "source"


def _shots(data, warnings):
    rows = data.get("shots", [])
    if not isinstance(rows, list):
        warnings.append("shots 不是镜头列表")
        return []
    result = [row for row in rows[:2048] if isinstance(row, dict)]
    if len(result) != len(rows):
        warnings.append("仅显示前 2048 个有效镜头对象")
    return result


def project_snapshot(project: Path) -> dict:
    from .read_states import asset_view, storyboard_view
    from .read_production import production_view
    from .read_quality import quality_view
    from .read_music import music_view, timeline_view
    from core.asset_tasks.flows import plan_flow

    root = _project_root(project)
    data, revision = paths.document(root, "project.json")
    state, problems = _observed(root, data, revision)
    warnings = [f"{key}：{problem}" for key, problem in sorted(problems.items())]
    shots = _shots(data, warnings)
    declared = _declared(data)
    media, truncated, media_revision = paths.inventory(root, declared)
    if truncated:
        warnings.append("媒体清单已达到工作台枚举上限")
    for row in media:
        row["role"] = _role(row["path"])
    media_paths = {row["path"] for row in media}
    production = data.get("production")
    flow_spec = production.get("flow") if isinstance(production, dict) else None
    try:
        if flow_spec and problems:
            flow = {"status": "blocked", "read_only": True, "blocked_reasons": ["部分流程证据不可安全读取"]}
        elif flow_spec and not isinstance(data.get("shots"), list):
            flow = {"status": "blocked", "read_only": True, "blocked_reasons": ["镜头结构无效或超限"]}
        else:
            flow = plan_flow(root)
    except _ERRORS as exc:
        flow = {"status": "blocked", "read_only": True, "blocked_reasons": [str(exc)]}
    asset_tasks, asset_rows = asset_view(root, data, media_paths, problems)
    quality, quality_rows = quality_view(root, data, shots, media_paths, problems)
    storyboard = storyboard_view(root, data, media_paths, problems)
    formal, formal_rows = production_view(root, data, shots, media_paths, flow, storyboard, revision, problems)
    music = music_view(root, problems)
    music_timeline = timeline_view(root, data, problems)
    from .action_analysis import analysis_view
    music_analysis = analysis_view(root, problems)
    from .read_soundtrack import soundtrack_view
    soundtrack = soundtrack_view(root, problems)
    from .action_postprocess import postprocess_view
    postprocess = postprocess_view(root, problems)
    from .read_music import is_candidate_path
    from .read_soundtrack import is_soundtrack_media
    locked_media = {row["relpath"]: row["sha256"] for row in music.get("candidates", [])
                    if row.get("relpath") and row.get("sha256")}
    soundtrack_rows = list(soundtrack.get("assets", []))
    current_mix = (soundtrack.get("timeline") or {}).get("mix")
    if isinstance(current_mix, dict):
        soundtrack_rows.append(current_mix)
    locked_media.update({row["path"]: row["sha256"] for row in soundtrack_rows
                         if row.get("path") and row.get("sha256")})
    # Generic media view may discover soundtrack candidates. Never present a
    # guessed file as an approved/streamable candidate: bind it to real ledger evidence.
    media = [({**row, "sha256": locked_media[row["path"]]} if row["path"] in locked_media else row)
             for row in media if not (is_soundtrack_media(row["path"]) or is_candidate_path(row["path"]))
             or row["path"] in locked_media]
    candidates = quality_rows + asset_rows + formal_rows
    display = {key: value for key, value in data.items() if key in _PROJECT_FIELDS}
    if "shots" in display:
        display["shots"] = shots
    counts = {"shots": len(shots), "media": len(media), "candidates": len(candidates),
              "candidate_types": dict(Counter(row["type"] for row in candidates)),
              "candidate_statuses": dict(Counter(row["status"] for row in candidates)),
              "asset_tasks": len(asset_tasks.get("tasks", []))}
    # Reject publication of a contradictory snapshot if the author saved while we read.
    if paths.document(root, "project.json")[1] != revision:
        raise paths.ReadBoundary("工程在生成工作台快照期间已发生变化，请刷新")
    return _scrub({
        "revision": revision, "state_revision": state, "media_revision": media_revision,
        "observation_revision": _combined_revision(state, media_revision),
        "title": _title(data, root.name), "kind": _kind(root, data), "project": display, "shots": shots,
        "media": media, "candidates": candidates, "asset_tasks": asset_tasks, "flow": flow,
        "quality": quality, "production": formal, "storyboard": storyboard,
        "music": music, "music_timeline": music_timeline, "music_analysis": music_analysis, "soundtrack": soundtrack, "postprocess": postprocess,
        "counts": counts, "warnings": warnings,
    }, root)
