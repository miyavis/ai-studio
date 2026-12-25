"""Immutable episode-local audio imports and explicit human source approvals."""
from __future__ import annotations

from contextlib import contextmanager
from pathlib import Path
import re

from ai_studio.core.asset_tasks.ledger import storage
from ai_studio.core.music import storage as audio_store, status as music_status
from ai_studio.core.project.director_init import _read, _single, _parse

BASE = "output/soundtrack"
MAX_AUDIO = 128 << 20
MAX_ASSETS = 128
ASSET_ID = re.compile(r"[a-z0-9][a-z0-9_-]{0,63}\Z")


def root_path(value):
    root = storage.root_path(value)
    _parse(_read(root, "project.json", 8 << 20))
    return root


def asset_id(value):
    storage.fail(isinstance(value, str) and ASSET_ID.fullmatch(value),
                 "音频素材 ID 须为 1–64 位小写字母数字/下划线/短横线")
    return value


def base(ident, digest):
    return f"{BASE}/assets/{asset_id(ident)}/{storage.ident(digest,64,'asset SHA-256')}"


def doc(root, rel):
    _single(root, rel)
    return storage.document(root, rel)


def write(root, rel, data, guard=None):
    _single(root, rel)
    storage.publish(root, rel, data, guard=guard)


@contextmanager
def claim(root):
    _single(root, BASE + "/claim.lock")
    with storage.claim(root, BASE, create=True) as acquired:
        storage.fail(acquired, "该工程已有配乐操作正在进行")
        yield


def _leafs(root):
    root_folder = storage.directory(root, BASE + "/assets")
    if not root_folder.exists():
        return []
    from itertools import islice
    result = []
    for index,folder in enumerate(islice(root_folder.iterdir(), MAX_ASSETS + 1)):
        storage.fail(index<MAX_ASSETS,"素材库目录数超过上限")
        ident = asset_id(folder.name)
        versions = storage.directory(root, f"{BASE}/assets/{ident}")
        storage.fail(versions == folder, "音频素材目录不安全")
        for row in islice(versions.iterdir(), MAX_ASSETS + 1):
            digest = storage.ident(row.name, 64, "asset version SHA")
            storage.directory(root, base(ident,digest))
            result.append((ident,digest))
            storage.fail(len(result) <= MAX_ASSETS, "素材库版本数超过上限")
    return sorted(result)


def read_asset(root, ident, digest, *, require_approved=False):
    prefix = base(ident,digest)
    rec = doc(root, prefix + "/import.json")
    suffix = rec.get("format")
    storage.fail(set(rec) == {"schema_version","asset_id","sha256","format","path",
                             "duration_seconds","channels","sample_rate","size","source"}
                 and rec["schema_version"] == 1 and rec["asset_id"] == ident
                 and rec["sha256"] == digest and suffix in (".wav",".flac",".mp3")
                 and rec["path"] == prefix + "/audio" + suffix
                 and isinstance(rec["source"],dict) and rec["source"].get("authorized") is True
                 and type(rec["duration_seconds"]) in (int,float) and 0 < rec["duration_seconds"] <= 600,
                 "音频素材导入凭据无效")
    source=rec["source"]
    storage.fail(source.get("source_sha256")==digest and source.get("kind") in
                 ("authorized-project-file","authorized-series-copy","authorized-music-candidate"),
                 "音频来源授权凭据无效")
    if source["kind"]=="authorized-music-candidate":
        storage.ident(source.get("candidate_id"),32,"original candidate ID")
        if source.get("original_approval_id") is not None:
            storage.ident(source["original_approval_id"],32,"original approval ID")
    else:
        storage.relative(source.get("relative_path"))
    # Verify actual bytes, not just existence of a past approval.
    audio_store.verify_audio(root, rec["path"], digest)
    _, info = _single(root, rec["path"])
    storage.fail(info is not None and info.st_size == rec["size"], "音频素材大小已变化")
    expected = {"schema_version":1,"decision":"approved","asset_id":ident,"sha256":digest,
                "import_sha256": audio_store.sha_object(rec)}
    approval_path = prefix + "/approval.json"
    _, approved = _single(root, approval_path)
    if approved is not None:
        storage.fail(doc(root, approval_path) == expected, "音频素材审批凭据已变化")
    storage.fail(not require_approved or approved is not None, f"音频素材 {ident} 尚未明确试听批准")
    return rec | {"status":"approved" if approved is not None else "candidate",
                  "approval_id":audio_store.sha_object(expected) if approved is not None else None}


def assets(root):
    rows = []
    for ident,digest in _leafs(root):
        try:
            rows.append(read_asset(root,ident,digest))
        except (OSError,ValueError,KeyError,TypeError,RuntimeError) as exc:
            rows.append({"asset_id":ident,"sha256":digest,"status":"blocked","reason":str(exc)})
    return rows


def _import(root, ident, data, suffix, digest, evidence, guard):
    prefix = base(ident,digest)
    _, prior = _single(root, prefix + "/import.json")
    if prior is not None:
        # Asset ID + same immutable bytes is reusable. Never modify its original
        # provenance; a new import must have completed independent authorization.
        return read_asset(root,ident,digest)
    known=_leafs(root)
    storage.fail((ident,digest) in known or len(known)<MAX_ASSETS, "素材库版本数达到上限")
    storage.fail(storage.sha(data) == digest, "音频 SHA-256 与指定来源不符")
    metadata = audio_store.inspect_bytes(data,suffix)
    metadata["duration_seconds"] = metadata.pop("duration")
    location = prefix + "/audio" + suffix
    record = {"schema_version":1,"asset_id":ident,"format":suffix,"path":location,
              "source":evidence,**metadata}
    write(root,location,data,guard)
    write(root,prefix + "/import.json",storage.encoded(record),guard)
    return read_asset(root,ident,digest)


def import_asset(project_dir, asset_id, path, sha256, *, authorized=False, series=False, guard=None):
    """Explicit import from this project or its immediately enclosing series audio folder."""
    storage.fail(authorized is True, "须确认该音频的使用授权，包括音乐/录音/衍生素材许可")
    root = root_path(project_dir)
    rel = storage.relative(path)
    storage.ident(sha256,64,"source SHA-256")
    if series:
        storage.fail(root.parent.parent.name.casefold() == "comic"
                     and (rel.startswith("audio/") or rel.startswith("assets/audio/")),
                     "系列素材只允许 projects/comic/<剧名>/audio 或 assets/audio 内的明确文件")
        source_root = storage.root_path(root.parent)
        kind = "authorized-series-copy"
    else:
        storage.fail(not rel.casefold().startswith(BASE.casefold() + "/"),
                     "素材账本不能再次导入为新来源；可明确使用其原版本")
        # Managed music candidates carry their own verified history. Use the
        # dedicated candidate import instead of inventing raw-file provenance.
        storage.fail(not rel.casefold().startswith("output/music/candidates/"),
                     "请使用 import-candidate 导入音乐候选")
        source_root = root
        kind = "authorized-project-file"
    with claim(root):
        _single(source_root,rel)
        data,suffix,digest = audio_store.input_audio(source_root,rel,sha256)
        _single(source_root,rel)
        def current():
            if guard:
                guard()
            _single(source_root,rel)
            audio_store.verify_audio(source_root,rel,digest)
        evidence = {"kind":kind,"relative_path":rel,"source_sha256":digest,"authorized":True}
        if series:
            evidence["series"] = root.parent.name
        return _import(root,asset_id,data,suffix,digest,evidence,current)


def import_candidate(project_dir, asset_id, candidate_id, sha256, *, authorized=False, guard=None):
    """Copy a verified, currently usable, explicitly chosen original/authorized candidate."""
    storage.fail(authorized is True, "须确认候选音乐的创作/使用权及模型许可")
    root = root_path(project_dir)
    storage.ident(candidate_id,32,"music candidate ID")
    storage.ident(sha256,64,"candidate SHA")
    def current():
        if guard:
            guard()
        state = music_status(root)
        row = next((r for r in state["candidates"] if r["candidate_id"] == candidate_id),None)
        storage.fail(row is not None and row["state"] == "ready" and not row["stale"]
                     and row["sha256"] == sha256, "音乐候选未就绪或已失效")
        return row,state["selected"]
    with claim(root):
        row,selected = current()
        _single(root,row["relpath"])
        data,suffix,digest = audio_store.input_audio(root,row["relpath"],sha256)
        evidence = {"kind":"authorized-music-candidate","candidate_id":candidate_id,
                    "route_id":row["route_id"],"mode":row["mode"],"source_sha256":digest,
                    "authorized":True,
                    "original_approval_id": selected["approval_id"] if selected and selected["candidate_id"] == candidate_id else None}
        return _import(root,asset_id,data,suffix,digest,evidence,current)


def approve_asset(project_dir, asset_id, sha256, *, guard=None):
    root = root_path(project_dir)
    with claim(root):
        row = read_asset(root,asset_id,sha256)
        rec = {k:v for k,v in row.items() if k not in ("status","approval_id")}
        # Inspect the actual source again before its first explicit approval,
        # rather than trusting metadata that may have changed since import.
        if row["status"]!="approved":
            data=_read(root,row["path"],MAX_AUDIO)
            meta=audio_store.inspect_bytes(data,row["format"])
            meta["duration_seconds"]=meta.pop("duration")
            storage.fail(all(meta[key]==rec.get(key) for key in meta),
                         "素材实际音频格式、时长或摘要与导入凭据不符")
        approval = {"schema_version":1,"decision":"approved","asset_id":asset_id,"sha256":sha256,
                    "import_sha256":audio_store.sha_object(rec)}
        def current():
            if guard:
                guard()
            now = read_asset(root,asset_id,sha256)
            storage.fail({k:v for k,v in now.items() if k not in ("status","approval_id")} == rec,
                         "试听期间素材发生变化")
        write(root,base(asset_id,sha256) + "/approval.json",storage.encoded(approval),current)
        return read_asset(root,asset_id,sha256,require_approved=True)
