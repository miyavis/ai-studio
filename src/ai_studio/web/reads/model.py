"""Read-only project browser, media inventory and existing review evidence."""

from __future__ import annotations

from collections import Counter
from contextlib import contextmanager, ExitStack
import hashlib
import json
from pathlib import Path
import re

from . import paths

_ERRORS = (OSError, ValueError, RuntimeError, TypeError, KeyError, AttributeError, OverflowError)
_ABS_PATH = re.compile(r"""(?<![\w:/])(?:[A-Za-z]:[/\\]|[/\\]{2}|/(?![/\s]))|file://""", re.I)
_PRIVATE_FIELD = re.compile(
    r"^(?:api[-_]?key|access[-_]?token|refresh[-_]?token|secret|secret[-_]?key|token|"
    r"password|passwd|credentials?|authorization|headers|private[-_]?key)$", re.I)
_PROJECT_FIELDS = {
    "title", "name", "kind", "mode", "description", "synopsis", "theme", "style_suffix",
    "negative_prompt", "character_anchor", "character_ref_image", "music", "lyrics", "series",
    "episode", "screenplay", "scenes", "characters", "locked_comic", "visual_assets", "quality",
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
    if (len(parts) == 2 and parts[0] in {"mv", "short", "comic"}) or (len(parts) == 3 and parts[0] == "comic"):
        if all(not part.startswith((".", "_")) for part in parts[1:]):
            return result
    raise paths.ReadBoundary("不是工作台支持的 MV、小短片或漫剧工程路径")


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
    if root.parent.name == "comic" or root.parent.parent.name == "comic":
        return "comic"
    if root.parent.name in ("mv", "short"):
        return "mv"
    settings = data.get("production")
    value = settings.get("kind") if isinstance(settings, dict) else None
    if value is None:
        value = data.get("production_kind") or data.get("kind") or data.get("mode")
    return {"mv": "mv", "comic": "comic", "animation": "comic"}.get(str(value), "unknown")


def _classification(root, data):
    kind = _kind(root, data)
    return {"kind": kind, "category": "short" if kind == "mv" and root.parent.name == "short" else kind}


def discover_projects(root: Path) -> list[dict]:
    try:
        projects = paths.root_dir(root)
    except FileNotFoundError:
        return []
    seen = 0
    total_bytes = 0
    results = []
    for group_name in ("mv", "short", "comic"):
        kind = "mv" if group_name == "short" else group_name
        try:
            group, _ = paths.checked(projects, group_name, directory=True)
            families = paths.children(group, limit=2048)
        except FileNotFoundError:
            continue
        except paths.ReadBoundary:
            continue
        for family in families:
            try:
                name = _project_id(group_name + "/" + family.name)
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
                row = {"id": project_id, "title": _scrub(title, directory),
                       "kind": kind, "revision": sha, "status": status}
                row["category"] = group_name
                results.append(row)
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


def _pika_template_revisions(project):
    spec = project.get("production")
    director = spec.get("director") if isinstance(spec, dict) else None
    if not (isinstance(director, dict) and director.get("phase") == "video"
            and director.get("video_workflow") == "pika-dialogue-take"):
        return None
    from ai_studio.core.comfy.runner import video_dialogue as take

    # These are the runner's fixed repo-owned files, never authored paths.
    # Observe byte changes even if their metadata was preserved.
    stamps = []
    for template in (take._TEMPLATE, take._LANDSCAPE, take._LANDSCAPE_LOWVRAM, take._PORTRAIT_LOWVRAM):
        try:
            with paths.stream(template.parent, template.name, limit=2 << 20) as (handle, info):
                raw = handle.read(info.st_size + 1)
                if len(raw) != info.st_size:
                    raise paths.ReadBoundary("Pika 模板在读取期间发生变化")
            stamps.append(hashlib.sha256(raw).hexdigest())
        except _ERRORS:
            stamps.append(None)
    return stamps


def _screenplay_confirmation(root, project):
    """Observe explicit editorial approval without rewriting frozen production input."""
    script = project.get("screenplay")
    if not isinstance(script, dict) or script.get("status") != "review_required" or not script.get("shots"):
        return None
    digest = hashlib.sha256(json.dumps(script, sort_keys=True, ensure_ascii=True,
                                       separators=(",", ":"), allow_nan=False).encode("ascii")).hexdigest()
    try:
        record, revision = paths.document(root, f"output/director/screenplay/{digest}.json", limit=4096)
    except _ERRORS:
        return None
    if (set(record) != {"schema_version", "screenplay_sha256", "decision", "confirmed_at", "source_message_id"}
            or type(record["schema_version"]) is not int or record["schema_version"] != 1
            or record["screenplay_sha256"] != digest or record["decision"] != "confirmed"
            or not isinstance(record["confirmed_at"], str) or not record["confirmed_at"].strip()
            or not isinstance(record["source_message_id"], str) or not record["source_message_id"].strip()):
        return None
    return record, revision


def _confirmed_screenplay(display, confirmation):
    if confirmation is not None:
        display["screenplay"] = {**display["screenplay"], "status": "confirmed",
                                 "confirmation": {"screenplay_sha256": confirmation[0]["screenplay_sha256"],
                                                  "confirmed_at": confirmation[0]["confirmed_at"]}}
    return display


def _observed(root, project, revision, *, _asset_versions=None):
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
    # Independent local delivery is observational only. Broken independent
    # evidence must never block or authorize the native production planner.
    states["local_delivery"] = paths.local_delivery_observation(root)
    from .production import editorial_mix_observation, layer_observation
    try:
        states["layer_inputs"] = layer_observation(root, revision)
    except _ERRORS:
        states["layer_inputs"] = None
        problems["production"] = "分层输入证据无法安全观察"
    try:
        states["editorial_mix_inputs"] = editorial_mix_observation(root, revision)
    except _ERRORS:
        # Mix observation is a delivery concern, never a visual production block.
        states["editorial_mix_inputs"] = None
    confirmation = _screenplay_confirmation(root, project)
    states["screenplay_confirmation"] = confirmation[1] if confirmation else None
    if (pika_templates := _pika_template_revisions(project)) is not None:
        states["pika_templates"] = pika_templates
    if _asset_versions is not None:
        _asset_versions.update(asset_tasks=states["asset_tasks"], authored=states["authored"],
                               local_delivery=states["local_delivery"], layer_inputs=states["layer_inputs"],
                               editorial_mix_inputs=states["editorial_mix_inputs"],
                               pika_templates=pika_templates,
                               screenplay_confirmation=confirmation)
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
    data, revision = paths.document(root, "project.json")
    from .music import is_candidate_path, permit_candidate_media

    declared = _declared(data)
    relative = paths.relative(relative)
    if paths.is_short_preview_media(relative):
        from .short_preview import open_preview_media
        with ExitStack() as stack:
            try:
                result = stack.enter_context(open_preview_media(root, relative, expected_sha256))
            except paths.ReadBoundary:
                # A historical independent export may coincidentally use this
                # filename. Its own full proof remains the only fallback.
                pass
            else:
                yield result
                return
    if paths.is_local_delivery_path(relative):
        from .delivery import permit_independent_media
        permit_independent_media(root, relative, expected_sha256)
        if Path(relative).name in paths.FINAL_ATTACHMENTS:
            from .short_preview import _open_member
            with _open_member(root, {"path": relative, "sha256": expected_sha256}, 512 << 20) as result:
                yield result
            return
        with paths.open_media_file(root, relative, {relative}, verified_delivery=True) as result:
            yield result
        return
    if relative.casefold().startswith(("output/production/layers/", "output/production/editorials/")):
        from .production import permit_layer_media
        permit_layer_media(root, data, revision, relative, expected_sha256)
        declared = declared | {relative}
    if is_candidate_path(relative):
        permit_candidate_media(root, relative, expected_sha256)
        declared = declared | {relative}
    from .soundtrack import is_soundtrack_media, permit_soundtrack_media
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


def _voice_previews(root, data, shots, media):
    from ai_studio.core.project.director_voice import _candidate_id, _speech_intent
    by_id = {s["shot_id"]: s for s in shots if type(s.get("shot_id")) is int}
    for row in media:
        match = re.fullmatch(r"output/tts/director/records/([a-f0-9]{64})/candidate\.(flac|wav|mp3)", row["path"])
        if not match:
            continue
        try:
            receipt, _ = paths.document(root, row["path"].rsplit(".", 1)[0] + ".json", limit=65536)
            sid = receipt["shot_id"]
            meta = receipt["audio"]
            if (type(sid) is int and sid in by_id and receipt.pop("path") == row["path"]
                    and receipt.pop("candidate_id") == match[1] == _candidate_id(receipt)
                    and meta["size"] == row["size"] and re.fullmatch("[0-9a-f]{64}", meta["sha256"])
                    and receipt["speech_intent_sha256"] == _speech_intent(data, by_id[sid])):
                row["voice_preview"] = {"shot_id": sid, "sha256": meta["sha256"], "duration": meta["duration"]}
        except _ERRORS:
            continue


def _shots(data, warnings):
    rows = data.get("shots", [])
    if not isinstance(rows, list):
        warnings.append("shots 不是镜头列表")
        return []
    result = [row for row in rows[:2048] if isinstance(row, dict)]
    if len(result) != len(rows):
        warnings.append("仅显示前 2048 个有效镜头对象")
    return result


def _reading_fields(data):
    fields = {key: data[key] for key in
              ("music", "lyrics", "screenplay", "description", "synopsis", "theme", "style_suffix") if key in data}
    brief = data.get("creative_brief")
    if isinstance(brief, dict):
        fields["creative_brief"] = {key: brief[key] for key in
                                    ("perspective", "story", "characters", "visual_direction",
                                     "meeting", "ending", "rituals") if key in brief}
        fields["creative_brief"].update({key: brief[key] for key in ("theme", "style", "edit_design")
                                         if isinstance(brief.get(key), str)})
    return fields


def project_outline(project: Path) -> dict:
    """Read only authored text. This response never certifies media or production status."""
    root = _project_root(project)
    data, revision = paths.document(root, "project.json")
    warnings = []
    shots = _shots(data, warnings)
    return _scrub({
        "outline": True, "revision": revision, "title": _title(data, root.name), **_classification(root, data),
        "project": _confirmed_screenplay(_reading_fields(data), _screenplay_confirmation(root, data)),
        "shots": shots, "counts": {"shots": len(shots)}, "warnings": warnings,
    }, root)


@paths.snapshot_digests()
def project_snapshot(project: Path) -> dict:
    from .states import asset_view, storyboard_view, recorded_assets
    from .production import production_view, saved_plan
    from .quality import quality_view
    from .music import music_view, timeline_view
    from ai_studio.core.asset_tasks.flows import flow_intent

    root = _project_root(project)
    data, revision = paths.document(root, "project.json")
    asset_versions = {}
    state, problems = _observed(root, data, revision, _asset_versions=asset_versions)
    warnings = [f"{key}：{problem}" for key, problem in sorted(problems.items())]
    if asset_versions["editorial_mix_inputs"] is None:
        warnings.append("完整混音来源无法安全观察")
    shots = _shots(data, warnings)
    declared = _declared(data)
    media, truncated, media_revision = paths.inventory(root, declared)
    if truncated:
        warnings.append("媒体清单已达到工作台枚举上限")
    for row in media:
        row["role"] = _role(row["path"])
    if any(row["role"] == "voice" for row in media):
        _voice_previews(root, data, shots, media)
    media_paths = {row["path"] for row in media}
    production = data.get("production")
    flow_spec = production.get("flow") if isinstance(production, dict) else None
    flow_report = None

    frozen = None
    flow = {"status": "disabled", "read_only": True}
    try:
        if isinstance(production, dict) and production.get("enabled") is True:
            if problems or not isinstance(data.get("shots"), list):
                raise ValueError("部分流程记录不可安全读取")
            frozen = saved_plan(root, revision)
            intent = (frozen or {}).get("production_flow")
            if not intent and flow_spec:
                intent = flow_intent(data, root)
            if intent:
                flow.update(mode=intent["mode"], intent=intent, status="needs_review" if intent["formal_ready"] else "blocked",
                            blocked_reasons=intent["blocked_reasons"])
            report = (frozen or {}).get("asset_task_review")
            if report and report.get("status") == "ready":
                flow_report = recorded_assets(root, report, data)
                if not flow_report["all_approved"]:
                    flow.update(status="blocked", blocked_reasons=["已登记素材发生变化"])
    except _ERRORS as exc:
        flow = {"status": "blocked", "read_only": True, "blocked_reasons": [str(exc)]}
    asset_tasks, asset_rows = asset_view(root, data, media_paths, problems, _flow_report=flow_report)
    if flow.get("intent"):
        flow["assets"] = {"status": "ready" if asset_tasks.get("all_approved") else "needs_review",
                          "counts": asset_tasks.get("counts", {})}
    quality, quality_rows = quality_view(root, data, shots, media_paths, problems)
    storyboard = storyboard_view(root, data, media_paths, problems)
    formal, formal_rows = production_view(root, data, shots, media_paths, flow, storyboard, frozen, problems)
    music = music_view(root, problems)
    music_timeline = timeline_view(root, data, problems)
    from ai_studio.web.reads.evidence.analysis import analysis_view
    music_analysis = analysis_view(root, problems)
    from .soundtrack import soundtrack_view
    soundtrack = soundtrack_view(root, problems)
    from ai_studio.web.reads.evidence.postprocess import postprocess_view
    postprocess = postprocess_view(root, problems)
    from .delivery import delivery_view, progress_view
    delivery = delivery_view(root, formal, postprocess, project=data, music=music, soundtrack=soundtrack,
                             music_timeline=music_timeline,
                             editorial_observed=asset_versions["editorial_mix_inputs"] is not None)
    # Direct, proof-bound video only. The directory itself is never inventoried
    # as a trusted media namespace; unbound cover/other attachments stay private.
    for row in delivery["independent"]:
        if row["verified"]:
            try:
                _, info = paths.checked(root, row["path"])
                media.append({"path": row["path"], "name": Path(row["path"]).name,
                              "kind": "video", "role": "independent_delivery", "sha256": row["sha256"],
                              "size": info.st_size, "version": f"{info.st_mtime_ns:x}-{info.st_ctime_ns:x}"})
            except _ERRORS:
                pass
    from .music import is_candidate_path
    from .soundtrack import is_soundtrack_media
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
    for row in formal_rows:
        if "layer" in row and row.get("path"):
            try:
                _, info = paths.checked(root, row["path"])
                media.append({"path": row["path"], "name": Path(row["path"]).name,
                              "kind": "video", "role": "production_candidate", "sha256": row["sha256"],
                              "layer": row["layer"],
                              "size": info.st_size, "version": f"{info.st_mtime_ns:x}-{info.st_ctime_ns:x}"})
            except _ERRORS:
                pass
    candidates = quality_rows + asset_rows + formal_rows
    director = production.get("director") if isinstance(production, dict) else None
    shot_progress, native_jobs = progress_view(root, formal, candidates, shots, director, delivery)
    display = {key: value for key, value in data.items() if key in _PROJECT_FIELDS}
    display.update(_reading_fields(data))
    _confirmed_screenplay(display, asset_versions["screenplay_confirmation"])
    if "shots" in display:
        display["shots"] = shots
    counts = {"shots": len(shots), "media": len(media), "candidates": len(candidates),
              "candidate_types": dict(Counter(row["type"] for row in candidates)),
              "candidate_statuses": dict(Counter(row["status"] for row in candidates)),
              "asset_tasks": len(asset_tasks.get("tasks", []))}
    # Reject publication of a contradictory snapshot if the author saved while we read.
    if "asset_tasks" not in problems and "authored" not in problems:
        # Reject mixed evidence if an asset or its approval changed during the read.
        current_assets = paths.check_evidence(root, _GROUPS["asset_tasks"])
        current_authored = paths.check_evidence(root, [(rel, False) for rel in sorted(declared)][:4096])
        if current_assets != asset_versions["asset_tasks"] or current_authored != asset_versions["authored"]:
            raise paths.ReadBoundary("素材证据在生成工作台快照期间已发生变化，请刷新")
    if asset_versions["layer_inputs"] is not None:
        from .production import layer_observation
        if asset_versions["layer_inputs"] != layer_observation(root, revision):
            raise paths.ReadBoundary("分层输入证据在读取期间发生变化")
    if asset_versions["editorial_mix_inputs"] is not None:
        from .production import editorial_mix_observation
        if asset_versions["editorial_mix_inputs"] != editorial_mix_observation(root, revision):
            raise paths.ReadBoundary("完整混音来源证据在读取期间发生变化")
    if asset_versions["local_delivery"] != paths.local_delivery_observation(root):
        raise paths.ReadBoundary("独立交付证据在生成工作台快照期间发生变化，请刷新")
    if asset_versions["pika_templates"] != _pika_template_revisions(data):
        raise paths.ReadBoundary("Pika 模板在生成工作台快照期间发生变化，请刷新")
    if asset_versions["screenplay_confirmation"] != _screenplay_confirmation(root, data):
        raise paths.ReadBoundary("Screenplay confirmation changed during snapshot; refresh")
    if paths.document(root, "project.json")[1] != revision:
        raise paths.ReadBoundary("工程在生成工作台快照期间已发生变化，请刷新")
    snapshot = _scrub({
        "revision": revision, "state_revision": state, "media_revision": media_revision,
        "observation_revision": _combined_revision(state, media_revision),
        "title": _title(data, root.name), **_classification(root, data), "project": display, "shots": shots,
        "media": media, "candidates": candidates, "asset_tasks": asset_tasks, "flow": flow,
        "quality": quality, "production": formal, "storyboard": storyboard,
        "music": music, "music_timeline": music_timeline, "music_analysis": music_analysis, "soundtrack": soundtrack, "postprocess": postprocess,
        "delivery": delivery, "shot_progress": shot_progress, "native_jobs": native_jobs,
        "counts": counts, "warnings": warnings,
    }, root)
    from .timeline import timeline_evidence
    snapshot["timeline_evidence"] = timeline_evidence(snapshot)
    snapshot["delivery"]["formal_status"] = snapshot["timeline_evidence"]["delivery"]["formal_status"]
    return snapshot
