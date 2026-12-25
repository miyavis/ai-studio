"""Explicit, content-addressed candidate review for visual production only.

All generated candidates are immutable files under output/review/quality;
a reviewer makes a selection before the canonical asset is materialized.
Existing projects use their legacy workflow unless quality.enabled is true.
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import tempfile
import time
from pathlib import Path

from core.cache.render import fingerprint, stable_seed
from core.asset_tasks.ledger import storage

STAGES = ("anchor", "preview", "image", "tail", "video")
REASONS = ("identity", "composition", "motion", "lip_sync", "artifact", "other")
IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp"}
VIDEO_EXTS = {".mp4", ".webm", ".mov", ".mkv"}


class QualityPending(RuntimeError):
    """A normal review checkpoint; no subsequent render is authorized."""


class QualityConflict(ValueError):
    """A concurrent quality mutation is in progress."""


def enabled(project):
    settings = (project or {}).get("quality", {})
    if not isinstance(settings, dict):
        raise ValueError("quality 必须为对象")
    if "enabled" in settings and not isinstance(settings["enabled"], bool):
        raise ValueError("quality.enabled 必须为布尔值")
    return settings.get("enabled", False)


def digest(path):
    h = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def _json(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".quality-", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(value, f, ensure_ascii=False, sort_keys=True, indent=2)
            f.write("\n")
        os.replace(tmp, path)
    finally:
        Path(tmp).unlink(missing_ok=True)


def _read(path, default=None):
    if not Path(path).exists():
        return default
    return json.loads(Path(path).read_text(encoding="utf-8"))


def _stage_id(stage, sid):
    if stage not in STAGES or isinstance(sid, bool) or not isinstance(sid, int):
        raise ValueError("非法候选阶段或镜头编号")
    if (stage == "anchor" and sid != 0) or (stage != "anchor" and sid < 1):
        raise ValueError("anchor 镜号为 0；其他阶段必须为正整数")


def _valid_seed(seed):
    if isinstance(seed, bool) or not isinstance(seed, int) or not 1 <= seed < 2**32:
        raise ValueError("seed 必须在 1..4294967295")
    return seed


def _count(count):
    if isinstance(count, bool) or not isinstance(count, int) or not 1 <= count <= 3:
        raise ValueError("候选数量必须为 1–3")
    return count


def preview_settings(project):
    cfg = (project or {}).get("quality", {})
    scale = cfg.get("preview_scale", 0.5)
    steps = cfg.get("preview_steps", 20)
    if isinstance(scale, bool) or not isinstance(scale, (float, int)) or not .35 <= scale <= 1:
        raise ValueError("quality.preview_scale 必须在 0.35–1 之间")
    if isinstance(steps, bool) or not isinstance(steps, int) or not 4 <= steps <= 40:
        raise ValueError("quality.preview_steps 必须在 4–40 之间")
    return float(scale), steps


def configure_preview(wf, project):
    scale, steps = preview_settings(project)
    for node in wf.values():
        inputs = node.get("inputs", {})
        if node.get("class_type") == "EmptyLatentImage":
            # Keep 16-pixel grid and intended orientation. No model quality guarantee.
            for dim in ("width", "height"):
                if isinstance(inputs.get(dim), int):
                    inputs[dim] = max(64, round(inputs[dim] * scale / 16) * 16)
        if node.get("class_type") == "KSampler" and isinstance(inputs.get("steps"), int):
            inputs["steps"] = min(inputs["steps"], steps)
    return wf


def context_id(*parts):
    return fingerprint("quality-v1", json.dumps(parts, ensure_ascii=False, sort_keys=True, default=str))


class CandidateStore:
    def __init__(self, project_root):
        self.root = Path(project_root).resolve()
        self.directory = self.root / "output" / "review" / "quality"
        if not self.directory.resolve().is_relative_to(self.root):
            raise ValueError("候选目录超出工程根目录")

    def checked(self, path, *, base=None):
        path = Path(path)
        base = Path(base) if base is not None else self.directory
        if not base.resolve().is_relative_to(self.root) or not path.resolve().is_relative_to(base.resolve()):
            raise ValueError("审核记录路径超出指定目录")
        return path

    def claim(self):
        """Serialize selection, retry and context changes with command-line callers."""
        return storage.claim(self.root, "output/review/quality", create=True)

    def stage_dir(self, stage, sid):
        _stage_id(stage, sid)
        path = self.directory / stage / f"{sid:03d}"
        return self.checked(path)

    def request(self, stage, sid):
        req = _read(self.checked(self.stage_dir(stage, sid) / "request.json"),
                    {"attempt": 0, "count": 1, "reason": "initial", "seed": None})
        if (not isinstance(req, dict) or type(req.get("attempt")) is not int or req["attempt"] < 0
                or req.get("reason") not in ("initial", *REASONS)):
            raise ValueError("无效的候选请求记录")
        _count(req.get("count"))
        if req.get("seed") is not None:
            _valid_seed(req["seed"])
            if req["count"] != 1:
                raise ValueError("显式 seed 只能生成一个候选")
        return req

    def invalidate_after(self, stage, sid):
        dependents = {"anchor": ("preview", "image", "tail", "video"),
                      "preview": ("image", "tail", "video"),
                      "image": ("tail", "video"), "tail": ("video",), "video": ()}
        targets = []
        for dest in dependents[stage]:
            paths = (self.directory / dest).glob("*/context.json") if stage == "anchor" else [
                self.stage_dir(dest, sid) / "context.json"]
            targets.extend(storage.checked(self.root, path.relative_to(self.root).as_posix()) for path in paths)
        for path in targets:
            if path.is_file():
                _json(path, {"context": f"invalidated-{time.time_ns()}"})

    def clear_edits(self, stages, *, storyboard=False):
        """Invalidate exact source stages while the caller holds claim()."""
        paths = [self.stage_dir(stage, sid) / name for stage, sid in sorted(set(stages))
                 for name in ("context.json", "selected.json")]
        if storyboard:
            paths += [self.directory / name for name in ("storyboard.json", "storyboard-preview.json")]
        paths = [storage.checked(self.root, path.relative_to(self.root).as_posix()) for path in paths]
        for path in paths:
            if path.is_file():
                _json(path, {"context": f"invalidated-{time.time_ns()}"} if path.name == "context.json"
                      else {"invalidated": True})

    def retry(self, stage, sid, reason, count=1, seed=None, *, guard=None):
        with self.claim() as acquired:
            if not acquired:
                raise QualityConflict("候选状态正在更新，请刷新后重试")
            if guard is not None:
                guard()
            return self._retry(stage, sid, reason, count, seed)

    def _retry(self, stage, sid, reason, count, seed):
        if reason not in REASONS:
            raise ValueError("未知重试原因")
        _count(count)
        if seed is not None:
            _valid_seed(seed)
            if count > 1:
                raise ValueError("显式 seed 只能生成一个候选")
        current = self.request(stage, sid)
        value = {"attempt": current["attempt"] + 1, "count": count,
                 "reason": reason, "seed": seed}
        _json(self.stage_dir(stage, sid) / "request.json", value)
        self.invalidate_after(stage, sid)
        return value

    def candidates(self, stage, sid, *, ident=None, context=None, attempt=None):
        base = self.stage_dir(stage, sid)
        rows = []
        if ident is not None:
            if not isinstance(ident, str) or not ident or not all(c.isalnum() or c == "-" for c in ident):
                return []
            metas = [base / ident / "candidate.json"]
        else:
            metas = sorted(base.glob("*/candidate.json"))
        for meta in metas:
            try:
                if not meta.resolve().is_relative_to(base.resolve()):
                    continue
                row = _read(meta)
                if not isinstance(row, dict) or (context is not None and row.get("context") != context) or (
                        attempt is not None and row.get("attempt") != attempt):
                    continue
                name = row["filename"]
                expected = VIDEO_EXTS if stage == "video" else IMAGE_EXTS
                if name not in {"asset" + suffix for suffix in expected} or row["id"] != meta.parent.name:
                    continue
                if row.get("stage") != stage or row.get("shot_id") != sid:
                    continue
                source = meta.parent / name
                if (source.resolve().is_relative_to(base.resolve()) and source.is_file()
                    and digest(source) == row["sha256"]):
                    rows.append({**row, "path": source})
            except (OSError, ValueError, KeyError, TypeError):
                continue
        return rows

    def current(self, stage, sid):
        return _read(self.checked(self.stage_dir(stage, sid) / "context.json"))

    def selected(self, stage, sid, context=None):
        base = self.stage_dir(stage, sid)
        selection = _read(self.checked(base / "selected.json"))
        active = self.current(stage, sid)
        if not isinstance(selection, dict) or not isinstance(active, dict) or not active.get("context"):
            return None
        context = context if context is not None else active["context"]
        if context != active["context"] or not selection.get("id"):
            return None
        req = self.request(stage, sid)
        for row in self.candidates(stage, sid, ident=selection["id"], context=context):
            approved_attempt = selection.get("request_attempt", row["attempt"])
            if approved_attempt == req["attempt"] and row["sha256"] == selection.get("sha256"):
                return row
        return None

    def plan(self, stage, sid, context, base_seed):
        with self.claim() as acquired:
            if not acquired:
                raise QualityPending("候选状态正在更新，请重试生产")
            return self._plan(stage, sid, context, base_seed)

    def _plan(self, stage, sid, context, base_seed):
        base = self.stage_dir(stage, sid)
        req = self.request(stage, sid)
        _json(base / "context.json", {"context": context})
        selected = self.selected(stage, sid, context)
        if selected:
            return selected, []
        present = {(r["slot"], r["seed"]) for r in self.candidates(stage, sid, context=context, attempt=req["attempt"])}
        jobs = []
        for slot in range(_count(req["count"])):
            seed = req.get("seed")
            if seed is None:
                seed = base_seed if req["attempt"] == 0 and slot == 0 else stable_seed(
                    "quality-variant", base_seed, stage, sid, req["attempt"], slot)
            _valid_seed(seed)
            if (slot, seed) not in present:
                jobs.append({"context": context, "attempt": req["attempt"], "slot": slot,
                             "seed": seed, "reason": req["reason"]})
        return None, jobs

    def save(self, stage, sid, spec, source, params=None):
        source = Path(source)
        exts = VIDEO_EXTS if stage == "video" else IMAGE_EXTS
        if source.suffix.lower() not in exts or not source.is_file() or source.stat().st_size <= 0:
            raise ValueError(f"候选文件无效: {source}")
        if (not isinstance(spec, dict) or type(spec.get("attempt")) is not int or spec["attempt"] < 0 or
                type(spec.get("slot")) is not int or not 0 <= spec["slot"] < 3 or
                not isinstance(spec.get("context"), str) or not spec["context"] or
                spec.get("reason") not in ("initial", *REASONS)):
            raise ValueError("无效的候选记录")
        _valid_seed(spec.get("seed"))
        base = self.stage_dir(stage, sid)
        base.mkdir(parents=True, exist_ok=True)
        sha = digest(source)
        # One directory per result; never overwrite an older candidate even if a job retries.
        ident = f"a{spec['attempt']}-v{spec['slot']}-{spec['seed']}-{sha[:10]}-{time.time_ns():x}"
        folder = base / ident
        folder.mkdir(exist_ok=False)
        filename = "asset" + source.suffix.lower()
        shutil.copy2(source, folder / filename)
        if digest(folder / filename) != sha:
            raise RuntimeError("候选复制校验失败")
        row = {**spec, "id": ident, "sha256": sha, "filename": filename,
               "stage": stage, "shot_id": sid, "params": params or {}}
        _json(folder / "candidate.json", row)
        return {**row, "path": folder / filename}

    def select(self, stage, sid, ident, *, from_history=False, guard=None):
        with self.claim() as acquired:
            if not acquired:
                raise QualityConflict("候选状态正在更新，请刷新后重试")
            return self._select(stage, sid, ident, from_history=from_history, guard=guard)

    def _select(self, stage, sid, ident, *, from_history, guard):
        req = self.request(stage, sid)
        active = self.current(stage, sid)
        row = next(iter(self.candidates(stage, sid, ident=ident)), None)
        if (not row or not isinstance(active, dict) or row["context"] != active.get("context")
                or (row["attempt"] != req["attempt"] and not (from_history and row["attempt"] < req["attempt"]))):
            raise ValueError("候选不存在、已损坏或不属于当前请求，请重新生成/选择当前版本")
        if guard is not None:
            guard(row, active, req)
        marker = self.checked(self.stage_dir(stage, sid) / "selected.json")
        selection = {"id": ident, "sha256": row["sha256"]}
        if row["attempt"] < req["attempt"]:
            # Re-approve previous matching inputs for this request only. Never rewind seeds/attempt IDs.
            selection["request_attempt"] = req["attempt"]
        if _read(marker) != selection:
            self.invalidate_after(stage, sid)
            _json(marker, selection)
        return row

    def approve_reference(self, path, *, guard=None, reset_selections=False):
        with self.claim() as acquired:
            if not acquired:
                raise QualityConflict("候选状态正在更新，请刷新后重试")
            return self._approve_reference(path, guard, reset_selections)

    def _approve_reference(self, path, guard, reset_selections):
        path = Path(path)
        if not path.is_file() or path.suffix.lower() not in IMAGE_EXTS:
            raise ValueError("定妆参考图不存在或格式无效")
        marker = self.checked(self.directory / "anchor" / "approved-reference.json")
        previous = _read(marker)
        current = {"sha256": digest(path), "path": str(path.resolve())}
        if guard is not None:
            guard(current)
        if previous and previous != current and reset_selections:
            stages = set()
            for stage in STAGES[1:]:
                folder = self.directory / stage
                self.checked(folder)
                for name in ("context.json", "selected.json"):
                    for item in folder.glob(f"*/{name}"):
                        if item.parent.name.isdigit() and int(item.parent.name) > 0:
                            stages.add((stage, int(item.parent.name)))
            self.clear_edits(stages, storyboard=True)
        _json(marker, current)
        if previous and previous != current and not reset_selections:
            self.invalidate_after("anchor", 0)
        return current

    def reference_approved(self, path):
        path = Path(path)
        approval = _read(self.checked(self.directory / "anchor" / "approved-reference.json"))
        return bool(approval and path.is_file() and str(path.resolve()) == approval["path"]
                    and digest(path) == approval["sha256"])

    def promote(self, row, destination, marker=None):
        """Copy only an explicitly selected candidate. Archive any old canonical file."""
        with self.claim() as acquired:
            if not acquired:
                raise QualityPending("候选状态正在更新，请重试生产")
            return self._promote(row, destination, marker)

    def _promote(self, row, destination, marker):
        def safe_output(path):
            path = Path(path).absolute()
            if not path.is_relative_to(self.root):
                raise ValueError("正式素材或审批记录路径超出工程")
            checked = storage.checked(self.root, path.relative_to(self.root).as_posix())
            if checked.is_file() and checked.lstat().st_nlink != 1:
                raise ValueError("正式素材或审批记录不可使用硬链接")
            return checked

        selected = self.selected(row["stage"], row["shot_id"])
        if not selected or selected["id"] != row["id"] or selected["sha256"] != row["sha256"]:
            raise ValueError("只有当前已选择且校验通过的候选可以晋升")
        src, dst = selected["path"], safe_output(destination)
        if marker is not None:
            marker = safe_output(marker)
        if src.suffix.lower() != dst.suffix.lower():
            raise ValueError(f"候选格式 {src.suffix} 不适合正式输出 {dst.suffix}")
        dst.parent.mkdir(parents=True, exist_ok=True)
        if dst.is_file() and digest(dst) == row["sha256"]:
            pass
        else:
            if dst.is_file():
                archive = self.directory / "archives" / row["stage"] / f"{row['shot_id']:03d}"
                self.checked(archive)
                archive.mkdir(parents=True, exist_ok=True)
                shutil.copy2(dst, archive / f"{time.time_ns()}-{dst.name}")
            fd, name = tempfile.mkstemp(prefix=".quality-", suffix=dst.suffix, dir=dst.parent)
            os.close(fd)
            try:
                shutil.copy2(src, name)
                if digest(name) != row["sha256"]:
                    raise ValueError("候选复制校验失败")
                os.replace(name, dst)
            finally:
                Path(name).unlink(missing_ok=True)
        if marker is not None:
            marker.parent.mkdir(parents=True, exist_ok=True)
            fd, name = tempfile.mkstemp(prefix=".quality-", dir=marker.parent)
            try:
                with os.fdopen(fd, "w", encoding="ascii") as stream:
                    stream.write(row["sha256"])
                    stream.flush()
                    os.fsync(stream.fileno())
                os.replace(name, safe_output(marker))
            finally:
                Path(name).unlink(missing_ok=True)
        return dst


def save_history(store, stage, sid, spec, history, comfy_output, params=None):
    """Preserve every compatible output instead of overwriting the last file."""
    root = Path(comfy_output).resolve()
    out = []
    for node in history.get("outputs", {}).values():
        keys = ("videos", "gifs", "images") if stage == "video" else ("images",)
        for key in keys:
            for item in node.get(key, []) or []:
                candidate = (root / item.get("subfolder", "") / item.get("filename", "")).resolve()
                if not candidate.is_relative_to(root) or not candidate.is_file():
                    continue
                # Workflow saves PNG/MP4; other formats cannot be silently renamed.
                expected = ".mp4" if stage == "video" else ".png"
                if candidate.suffix.lower() != expected:
                    continue
                out.append(store.save(stage, sid, spec, candidate, params))
    return out


def wait_message(stage, ids):
    return QualityPending(f"{stage} 阶段待选择镜头 {sorted(set(ids))}。运行 python -m cli.review_shots <项目目录> gallery / select 后续跑。")


def _resolve_reference(root, value):
    if not value:
        return None
    path = Path(value)
    if path.is_absolute():
        return path
    # Prefer project-relative input; retain legacy repo-relative behavior.
    from core.comfy.client import BASE_DIR
    direct = Path(root) / path
    return direct if direct.exists() else BASE_DIR / path


def _uses_global_reference(project, shot):
    """Explicit per-shot casting (even an empty cast) overrides the global identity."""
    from core.comfy.runner.image_plan import _is_anchor_shot
    anchor = str(project.get("character_anchor") or "").strip()
    if shot.get("visual_ref_image") or "cast" in shot or shot.get("no_anchor"):
        return False
    return _is_anchor_shot(shot, anchor) if anchor else bool(project.get("character_ref_image"))


def _shot_refs(project, shot, root, anchor_ref):
    from .storyboard import resolve_shot_references
    result = []
    explicit = _resolve_reference(root, shot.get("visual_ref_image"))
    if explicit:
        if not explicit.is_file():
            raise FileNotFoundError(f"镜头参考图不存在: {explicit}")
        result.append(explicit)
    result.extend(resolve_shot_references(project, shot, root))
    if anchor_ref and _uses_global_reference(project, shot):
        result.insert(0, anchor_ref)
    # Limit reference count to what the reviewed workflow can support; never silently truncate.
    result = list(dict.fromkeys(Path(p).resolve() for p in result))
    if len(result) > 3:
        raise ValueError("每镜最多 3 张资产参考图；请先选择最重要的角色/场景参考")
    return result


def approved_opening(store, project, shot, frame):
    """Check the reviewed candidate, its live inputs and the promoted bytes."""
    from .storyboard import _verify_brief
    sid = shot["shot_id"]
    chosen = store.selected("image", sid)
    if not chosen or not frame.is_file() or digest(frame) != chosen["sha256"]:
        raise QualityPending(f"第 {sid} 镜需要当前已选择且已晋升的首帧")
    if "shot" in chosen.get("params", {}) or "visual_review_key" in chosen.get("params", {}):
        preview = store.selected("preview", sid)
        try:
            if preview:
                _verify_brief(project, shot, "preview", store.root, store, preview, None)
            _verify_brief(project, shot, "image", store.root, store, chosen, preview)
        except (ValueError, OSError) as exc:
            raise QualityPending(f"第 {sid} 镜首帧输入已变化：{exc}") from exc
    return chosen


def _frame_context(project, shot, keyframes_dir, mode, stage, store, wf_sig, anchor_ref):
    """Derive the renderer's exact still inputs without building or submitting a graph."""
    from core.prompts.h3 import resolve_shot_cast, tailframe_prompt

    root = store.root
    anchor = str(project.get("character_anchor") or "").strip()
    style = str(project.get("style_suffix") or "")
    neg = str(project.get("negative_prompt") or "")
    sid = 0 if stage == "anchor" else shot["shot_id"]
    if stage == "anchor":
        refs, override = [], str(project.get("quality", {}).get("anchor_prompt") or
                                  shot.get("keyframe_t2i_prompt") or anchor)
    elif stage == "tail":
        refs, override = [keyframes_dir / f"{sid:03d}.png"], tailframe_prompt(shot, project)
        if not override:
            raise ValueError(f"第 {sid} 镜缺失尾帧提示词")
        approved_opening(store, project, shot, refs[0])
    else:
        refs, override = _shot_refs(project, shot, root, anchor_ref), None
        if stage == "image":
            preview = store.selected("preview", sid)
            if not preview:
                raise wait_message("preview", [sid])
            # Guide the full render by the reviewed composition plus asset references.
            refs = [preview["path"], *refs]
    asset_notes = []
    asset_defs = project.get("visual_assets") or {}
    casting = resolve_shot_cast(project, shot)
    explicit_cast = stage != "anchor" and casting.members is not None
    effective_anchor = "" if explicit_cast else anchor
    if explicit_cast:
        asset_notes.append(casting.frame_clause().rstrip("."))
    if shot.get("scene_id"):
        scene_id = shot["scene_id"]
        asset = asset_defs.get("scenes", {}).get(scene_id, {})
        notes = [str(asset.get(k) or "").strip() for k in ("name", "description", "outfit")]
        if any(notes):
            asset_notes.append(f"{scene_id}: " + "; ".join(v for v in notes if v))
    if asset_notes and stage != "anchor":
        override = (override if override is not None else str(shot.get("keyframe_t2i_prompt") or "")) + (
            ". Approved asset details: " + ". ".join(asset_notes))
    for ref in refs:
        if not Path(ref).is_file():
            raise FileNotFoundError(f"参考图不存在：{ref}")
    refs = list(dict.fromkeys(Path(p).resolve() for p in refs))
    cfg = preview_settings(project) if stage == "preview" else None
    visual_inputs = {k: shot.get(k) for k in (
        "shot_id", "keyframe_t2i_prompt", "endframe_t2i_prompt", "no_anchor",
        "visual_ref_image", "cast", "scene_id", "negative_prompt")}
    params = {"shot": visual_inputs, "prompt_override": override, "style": style,
              "negative": shot.get("negative_prompt") or neg, "anchor": effective_anchor,
              "workflow": wf_sig, "mode": mode, "preview": cfg,
              "refs": [{"path": str(p), "sha256": digest(p)} for p in refs]}
    if stage in ("preview", "image"):
        from .storyboard import visual_review_key
        params["visual_review_key"] = visual_review_key(project, shot, stage)
    ctx = context_id(params)
    requested_seeds = shot.get("quality_seeds") or {}
    if not isinstance(requested_seeds, dict):
        raise ValueError("quality_seeds 必须为阶段 → seed 的对象")
    seed = _valid_seed(requested_seeds[stage]) if stage in requested_seeds else stable_seed("quality-image", mode, stage, sid)
    ctx = context_id(ctx, seed)
    return sid, ctx, seed, params, refs, override, effective_anchor


def _frame_jobs(wf_path, project, shots, keyframes_dir, mode, stage, anchor_ref=None):
    from core.comfy import client as comfy
    from core.comfy.runner import image_plan
    from core.comfy.runner.common import TASK_TIMEOUT_SEC
    from core.cache.render import workflow_signature
    root = Path(keyframes_dir).parent
    store = CandidateStore(root)
    wf_sig = workflow_signature(wf_path)
    wf_base = comfy.load_json_tolerant(wf_path)
    style = str(project.get("style_suffix") or "")
    tasks, pending, selected_rows = [], [], {}
    for shot in shots:
        sid, ctx, seed, params, refs, override, effective_anchor = _frame_context(
            project, shot, keyframes_dir, mode, stage, store, wf_sig, anchor_ref)
        row, plans = store.plan(stage, sid, ctx, seed)
        if row:
            selected_rows[sid] = row
            continue
        pending.append(sid)
        for spec in plans:
            # Build the existing quality-preserving workflow without consulting legacy cache.
            tmp = store.stage_dir(stage, sid) / "working"
            _, task, _ = image_plan._build_single_keyframe_task(
                shot, base_wf=wf_base, wf_sig=wf_sig, keyframes_dir=tmp, mode=mode,
                anchor=effective_anchor, norm_anchor=image_plan._norm_ws(effective_anchor), proj_style=style,
                proj_neg=params["negative"], ref_uploaded=None, ref_sig="",
                frame_kind="tail" if stage == "tail" else "first", prompt_override=override,
                reference_image_paths=refs, seed_override=spec["seed"], bypass_cache=True)
            wf = task[1]
            if stage == "preview":
                configure_preview(wf, project)
            key = f"{stage}-{sid}-{spec['attempt']}-{spec['slot']}"
            comfy.set_output_prefix(wf, f"quality/{key}_{time.time_ns()}_")
            # Persist actual graph values, not just the requested defaults.
            execution = {}
            for node in wf.values():
                if node.get("class_type") in ("TextEncodeQwenImage21", "KSampler", "EmptyLatentImage"):
                    execution.update({k: v for k, v in node.get("inputs", {}).items()
                                      if k in ("prompt", "negative_prompt", "seed", "steps", "cfg",
                                               "sampler_name", "scheduler", "denoise", "width", "height",
                                               "resolution", "batch_size") and not isinstance(v, list)})
            tasks.append((key, sid, spec, wf, {**params, "prompt": execution.get("prompt", override),
                                                "render": execution}))
    submissions = {}
    results = {}
    for batch in comfy.batched(tasks):
        submissions.update(comfy.queue_prompts([(key, wf) for key, _, _, wf, _ in batch]))
    if submissions:
        results = comfy.wait_for_all(submissions, timeout_sec=TASK_TIMEOUT_SEC)
    failed = []
    for key, sid, spec, _, params in tasks:
        res = results.get(key) or {}
        if res.get("status") != "success" or not save_history(
                store, stage, sid, spec, res.get("history") or {}, comfy.output_dir(), params):
            failed.append(sid)
    if tasks:
        comfy.free_vram()
    if failed:
        raise RuntimeError(f"{stage} 渲染失败：{sorted(set(failed))}；已有候选保留")
    if pending:
        raise wait_message(stage, pending)
    return selected_rows


def render_frames(wf_path, project, shots, keyframes_dir, mode, *, tail=False):
    from core.asset_tasks.gate import require_legacy_asset_tasks_safe
    require_legacy_asset_tasks_safe(project)
    from core.comfy.runner import image_plan
    root = Path(keyframes_dir).parent
    store = CandidateStore(root)
    if tail:
        rows = _frame_jobs(wf_path, project, shots, keyframes_dir, mode, "tail")
        for sid, row in rows.items():
            store.promote(row, keyframes_dir / f"{sid:03d}_end.png")
        return {sid: "success" for sid in rows}
    anchor = str(project.get("character_anchor") or "").strip()
    explicit = project.get("character_ref_image")
    anchor_ref = _resolve_reference(root, explicit) if explicit else root / "character_ref.png"
    global_shots = [s for s in shots if _uses_global_reference(project, s)]
    if global_shots:
        generated = not explicit and (store.current("anchor", 0) or store.request("anchor", 0)["attempt"]
                                      or not anchor_ref.exists())
        if generated:
            # Always re-plan against current anchor inputs. A previous approval must not
            # silently lock an obsolete look when the character brief/workflow changes.
            boot = image_plan._pick_bootstrap_anchor_sid(global_shots, anchor)
            if boot is None:
                raise ValueError("缺少可用定妆镜头，请指定 character_ref_image 或 visual_assets")
            rows = _frame_jobs(wf_path, project, [s for s in global_shots if s["shot_id"] == boot],
                               keyframes_dir, mode, "anchor")
            store.promote(rows[0], anchor_ref)
            store.approve_reference(anchor_ref)
        elif not store.reference_approved(anchor_ref):
            raise QualityPending("定妆参考图待审核：使用 python -m cli.review_shots <项目目录> approve-reference")
    else:
        anchor_ref = None
    _frame_jobs(wf_path, project, shots, keyframes_dir, mode, "preview", anchor_ref)
    rows = _frame_jobs(wf_path, project, shots, keyframes_dir, mode, "image", anchor_ref)
    for sid, row in rows.items():
        store.promote(row, keyframes_dir / f"{sid:03d}.png",
                      root / "output" / "review" / "images" / f"{sid:03d}.ok")
    return {sid: "success" for sid in rows}


def validate_quality_project(project, root):
    if not enabled(project):
        return
    preview_settings(project)
    if "storyboard_review" in project["quality"] and not isinstance(project["quality"]["storyboard_review"], bool):
        raise ValueError("quality.storyboard_review 必须为布尔值")
    from .storyboard import resolve_shot_references
    explicit = _resolve_reference(root, project.get("character_ref_image"))
    if explicit and not explicit.is_file():
        raise FileNotFoundError("指定的 character_ref_image 不存在")
    from .storyboard import _ordered_shots
    for shot in _ordered_shots(project):
        if not str(shot.get("keyframe_t2i_prompt") or "").strip():
            raise ValueError(f"第 {shot.get('shot_id')} 镜缺少首帧提示词")
        values = shot.get("quality_seeds") or {}
        if not isinstance(values, dict) or any(k not in STAGES for k in values):
            raise ValueError("quality_seeds 必须为有效阶段的 seed 对象")
        for seed in values.values():
            _valid_seed(seed)
        resolve_shot_references(project, shot, root)
        reference = _resolve_reference(root, shot.get("visual_ref_image"))
        if reference and not reference.is_file():
            raise FileNotFoundError(f"镜头专用参考图不存在: {reference}")


def write_gallery(root, project, stage_filter=None):
    """Generate local HTML review cards; no server, no external assets or auto approval."""
    from html import escape
    from urllib.parse import quote
    store = CandidateStore(root)
    store.directory.mkdir(parents=True, exist_ok=True)
    cards = []
    for stage in STAGES:
        if stage_filter and stage != stage_filter:
            continue
        for sid in ([0] if stage == "anchor" else sorted(s["shot_id"] for s in project["shots"])):
            ctx, req = store.current(stage, sid), store.request(stage, sid)
            selected = store.selected(stage, sid)
            for row in store.candidates(stage, sid):
                current = ctx and row["context"] == ctx["context"] and row["attempt"] == req["attempt"]
                state = "已选" if selected and row["id"] == selected["id"] else "当前候选" if current else "历史"
                url = quote(row["path"].relative_to(store.directory).as_posix(), safe="/")
                media = (f'<video controls preload="metadata" src="{url}"></video>' if stage == "video"
                         else f'<img loading="lazy" src="{url}" alt="候选图">')
                prompt = row.get("params", {}).get("prompt") or row.get("params", {}).get("shot", {}).get("keyframe_t2i_prompt") or ""
                historical = ctx and row["context"] == ctx["context"] and row["attempt"] < req["attempt"]
                command = f'python -m cli.review_shots <工程目录> select {stage} {sid} {row["id"]}' + (
                    " --from-history" if historical else "")
                cards.append(f'<article><h3>{stage} · {sid:03d} · {state}</h3>{media}'
                             f'<p>seed={row["seed"]} · {escape(row["reason"])}</p>'
                             f'<details><summary>参数 / 提示词</summary><pre>{escape(str(prompt))}</pre></details>'
                             + (f'<p>选择命令：</p><pre>{escape(command)}</pre>' if current or historical else '') + '</article>')
    path = store.checked(store.directory / "gallery.html")
    path.write_text('<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">'
                    '<title>ai-studio 候选审核</title><style>body{font:15px system-ui;background:#101827;color:#eef;max-width:1500px;margin:24px auto;padding:12px}'
                    'main{display:grid;grid-template-columns:repeat(auto-fill,minmax(300px,1fr));gap:16px}article{background:#1c293d;padding:14px;border-radius:12px}'
                    'img,video{width:100%;max-height:420px;object-fit:contain;background:#080e16}pre{white-space:pre-wrap;overflow-wrap:anywhere}h3{color:#9ad}</style>'
                    '<h1>候选与镜头审批</h1><p>对照候选；仅复制当前候选选择命令，执行后续跑。旧素材保持不变。</p><main>'
                    + ("".join(cards) or "<p>尚无有效候选。</p>") + '</main></html>', encoding="utf-8")
    return path


def storyboard_durations(root):
    path = Path(root) / "output" / "镜头时长.json"
    return _read(path) if path.is_file() else None


def ensure_storyboard_review(project, root, durations=None, *, guard=None):
    if not enabled(project) or not (project.get("quality") or {}).get("storyboard_review", False):
        return
    store = CandidateStore(root)
    with store.claim() as acquired:
        if not acquired:
            raise QualityPending("候选状态正在更新，请重试生产")
        return _ensure_storyboard_review(project, store, durations, guard)


def _ensure_storyboard_review(project, store, durations, guard):
    from .storyboard import prepare_formal_storyboard
    root = store.root
    approved = store.checked(store.directory / "storyboard.json")
    pending = store.checked(store.directory / "storyboard-preview.json")
    durations = storyboard_durations(root) if durations is None else durations
    snapshot = prepare_formal_storyboard(project, root, durations)
    record = snapshot.record
    if guard is not None:
        guard(snapshot)
    # Even a previously approved review must still exist exactly as presented.
    if _read(approved) == record and _read(pending) == record:
        snapshot.verify()
        return
    snapshot.publish()
    if _read(pending) != record:
        if approved.is_file():
            _json(approved, {"version": 2, "superseded": True})
        _json(pending, record)
    index = (snapshot.folder / "index.html").relative_to(store.root).as_posix()
    raise QualityPending(f"正式分镜待审核：打开 {index}，确认后运行 "
                         f"python -m cli.review_shots <工程目录> approve-storyboard {snapshot.review_id}")


def approve_storyboard(project, root, review_id, *, guard=None):
    store = CandidateStore(root)
    with store.claim() as acquired:
        if not acquired:
            raise QualityConflict("候选状态正在更新，请刷新后重试")
        return _approve_storyboard(project, store, review_id, guard)


def _approve_storyboard(project, store, review_id, guard):
    from .storyboard import prepare_formal_storyboard
    if (not isinstance(review_id, str) or len(review_id) != 64 or
            any(c not in "0123456789abcdef" for c in review_id)):
        raise ValueError("请打开正式分镜审核页，复制含完整版本 ID 的批准命令")
    if not enabled(project) or not (project.get("quality") or {}).get("storyboard_review", False):
        raise ValueError("本工程未启用正式分镜版本审核")
    root = store.root
    snapshot = prepare_formal_storyboard(project, root, storyboard_durations(root))
    if (review_id != snapshot.review_id or
            _read(store.checked(store.directory / "storyboard-preview.json")) != snapshot.record):
        raise ValueError("正式分镜版本已变化或尚未生成，请重新运行生产线并审核当前版本")
    snapshot.verify()
    if guard is not None:
        guard()
    _json(store.checked(store.directory / "storyboard.json"), snapshot.record)
