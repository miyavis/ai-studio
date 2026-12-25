"""Content-addressed candidate store and review entry points.

All generated candidates are immutable files under output/review/quality;
a reviewer makes a selection before the canonical asset is materialized.
Existing projects use their legacy workflow unless quality.enabled is true.
"""
from __future__ import annotations

import os
import shutil
import tempfile
import time
from pathlib import Path

from ai_studio.core.asset_tasks.ledger import storage
from ai_studio.core.cache.render import stable_seed

from .quality_contract import (
    IMAGE_EXTS, REASONS, STAGES, VIDEO_EXTS, QualityConflict, QualityPending,
    _count, _json, _read, _stage_id, _valid_seed, configure_preview, context_id,
    digest, enabled, preview_settings, wait_message,
)
from .quality_frames import (
    _frame_context, _frame_jobs, _shot_refs, _uses_global_reference,
    approved_opening, render_frames, save_history, validate_quality_project,
)
from .quality_review import (
    _approve_storyboard, _ensure_storyboard_review, approve_storyboard,
    ensure_storyboard_review, storyboard_durations, write_gallery,
)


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


def _resolve_reference(root, value):
    if not value:
        return None
    path = Path(value)
    if path.is_absolute():
        return path
    # Prefer project-relative input; retain legacy repo-relative behavior.
    from ai_studio.core.comfy.client import BASE_DIR
    direct = Path(root) / path
    return direct if direct.exists() else BASE_DIR / path
