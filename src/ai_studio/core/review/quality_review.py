"""Human-facing review artifacts and formal storyboard approval records."""
from __future__ import annotations

from pathlib import Path

from .quality_contract import STAGES, QualityConflict, QualityPending, _json, _read, enabled


def write_gallery(root, project, stage_filter=None):
    """Generate local HTML review cards; no server, no external assets or auto approval."""
    from .quality import CandidateStore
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
                command = f'python -m ai_studio.cli.review_shots <工程目录> select {stage} {sid} {row["id"]}' + (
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
    from .quality import CandidateStore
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
                         f"python -m ai_studio.cli.review_shots <工程目录> approve-storyboard {snapshot.review_id}")


def approve_storyboard(project, root, review_id, *, guard=None):
    from .quality import CandidateStore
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
