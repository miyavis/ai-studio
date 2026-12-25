"""Project-local immutable candidate receipts and atomic active selection."""
from __future__ import annotations

import hashlib
import json
import math
import os
from pathlib import Path
import re
import subprocess
import tempfile
from uuid import uuid4

from ai_studio.core.asset_tasks.ledger import storage
from ai_studio.core.media.utils import ffmpeg_bin, ffprobe_bin

from .config import MODES, ROUTES, MusicError, need

BASE = "output/music"
RECORDS = BASE + "/records"
SELECTION = BASE + "/selection.json"
_CANDIDATE = re.compile(r"[a-f0-9]{32}\Z")
_HASH = re.compile(r"[a-f0-9]{64}\Z")
_AUDIO_FORMATS = {".wav": "wav", ".flac": "flac", ".mp3": "mp3"}
MAX_AUDIO = 128 << 20
MAX_CANDIDATES = 100
MAX_SECONDS = 600
MAX_ATTEMPTS = 5


def candidate_id(value):
    need(isinstance(value, str) and _CANDIDATE.fullmatch(value), "无效的音乐候选或定稿编号")
    return value


def digest(value):
    need(isinstance(value, str) and _HASH.fullmatch(value), "无效的音乐 SHA-256")
    return value


def uid():
    return uuid4().hex


def sha_object(record):
    return storage.sha(storage.encoded(record))


def _unique_fields(pairs):
    doc = {}
    for key, value in pairs:
        need(key not in doc, f"项目 JSON 包含重复字段：{key}")
        doc[key] = value
    return doc


def project(root):
    raw = storage.bounded(root, "project.json", 4 << 20)
    doc = json.loads(raw.decode("utf-8-sig"), object_pairs_hook=_unique_fields, parse_constant=lambda v: need(False, f"无效项目 JSON：{v}"))
    need(isinstance(doc, dict), "project.json 必须是对象")
    return doc, hashlib.sha256(raw).hexdigest()


def base(candidate):
    return RECORDS + "/" + candidate_id(candidate)


def path(root, relative, *, mkdir=False):
    p = storage.checked(root, relative, mkdir=mkdir)
    if p.exists():
        need(p.lstat().st_nlink == 1, "音乐工程路径不得是硬链接")
    return p


def candidate_path(cid, suffix):
    need(suffix in _AUDIO_FORMATS, "音乐文件扩展名仅支持 WAV、FLAC、MP3")
    return f"{BASE}/candidates/{candidate_id(cid)}{suffix}"


def record_bytes(row):
    return storage.encoded({"record": row, "sha256": sha_object(row)})


def read(root, relative):
    try:
        path(root, relative)
        document = storage.document(root, relative)
    except FileNotFoundError:
        return None
    row = document.get("record")
    need(isinstance(row, dict) and set(document) == {"record", "sha256"}
         and document["sha256"] == sha_object(row), "音乐记录校验和不匹配")
    return row


def write(root, relative, row, *, guard=None):
    path(root, relative, mkdir=True)
    storage.publish(root, relative, record_bytes(row), guard=guard)


def selection(root):
    rec = read(root, SELECTION)
    if rec is None:
        return None
    need(set(rec) == {"approval_id", "candidate_id", "candidate_sha256", "previous_approval_id"},
         "音乐定稿记录不完整")
    candidate_id(rec["approval_id"])
    candidate_id(rec["candidate_id"])
    digest(rec["candidate_sha256"])
    if rec["previous_approval_id"] is not None:
        candidate_id(rec["previous_approval_id"])
    prior = read(root, f'{BASE}/approvals/{rec["approval_id"]}.json')
    need(prior == rec, "音乐定稿缺少原始审批凭据")
    return rec


def activate(root, row, guard):
    rel = SELECTION
    target = path(root, rel, mkdir=True)
    old = storage.version(root, rel) if target.exists() else None
    parent = target.parent.stat()
    tmp = None
    try:
        with tempfile.NamedTemporaryFile(dir=target.parent, prefix=".selection-", delete=False) as fp:
            tmp = Path(fp.name)
            fp.write(record_bytes(row))
            fp.flush()
            os.fsync(fp.fileno())
        if guard:
            guard()
        path(root, rel)
        current = target.parent.stat()
        need((current.st_dev, current.st_ino) == (parent.st_dev, parent.st_ino), "音乐目录已变化")
        need((storage.version(root, rel) if target.exists() else None) == old, "音乐定稿已变化，请重新加载")
        os.replace(tmp, target)
    finally:
        if tmp is not None:
            current = target.parent.stat()
            if (current.st_dev, current.st_ino) == (parent.st_dev, parent.st_ino):
                tmp.unlink(missing_ok=True)


def ids(root):
    folder = storage.directory(root, RECORDS)
    if not folder.exists():
        return []
    result = []
    with os.scandir(folder) as entries:
        for index, entry in enumerate(entries):
            need(index < MAX_CANDIDATES and _CANDIDATE.fullmatch(entry.name) and entry.is_dir(follow_symlinks=False),
                 "音乐记录目录损坏或超出候选上限")
            result.append(entry.name)
    return sorted(result)


def input_audio(root, rel, expected_sha=None):
    rel = storage.relative(rel)
    p = path(root, rel)
    suffix = p.suffix.lower()
    need(suffix in _AUDIO_FORMATS, "音乐文件扩展名仅支持 WAV、FLAC、MP3")
    data = storage.bounded(root, rel, MAX_AUDIO)
    path(root, rel)
    sha = hashlib.sha256(data).hexdigest()
    if expected_sha is not None:
        need(sha == digest(expected_sha), "音乐文件已更改，SHA-256 不匹配")
    return data, suffix, sha


def verify_audio(root, rel, expected_sha):
    """Bounded streaming hash for current-selection checks, without decoding."""
    rel = storage.relative(rel)
    path(root, rel)
    before = storage.version(root, rel)
    need(0 < before[2] <= MAX_AUDIO, "音乐文件大小无效")
    total = 0
    h = hashlib.sha256()
    with storage.verified_read(root, rel, before, single_link=True, reject=need,
                               open_message="音乐文件在打开时已变化",
                               read_message="音乐文件在读取时已变化") as stream:
        for data in iter(lambda: stream.read(1 << 20), b""):
            total += len(data)
            need(total <= before[2], "音乐文件在读取时已变化")
            h.update(data)
    path(root, rel)
    need(total == before[2] and storage.version(root, rel) == before
         and h.hexdigest() == digest(expected_sha), "音乐文件已更改，SHA-256 不匹配")


def _probe(path, suffix):
    exe = ffprobe_bin()
    need(exe, "需要 ffprobe 检查音频格式和实际时长，请将它加入 PATH")
    try:
        run = subprocess.run([exe, "-v", "error", "-protocol_whitelist", "file",
                              "-format_whitelist", _AUDIO_FORMATS[suffix], "-show_entries",
                              "format=format_name,duration:stream=codec_type,channels,sample_rate,duration",
                              "-of", "json", str(path)], capture_output=True, timeout=20, check=True)
        value = json.loads(run.stdout)
        streams, fmt = value.get("streams", []), value.get("format", {})
        # MP3/FLAC may embed cover art. Require clear single audio essence so
        # later readers don't interpret attached visual/video streams.
        if len(streams) != 1 or streams[0].get("codec_type") != "audio" or fmt.get("format_name") != _AUDIO_FORMATS[suffix]:
            raise MusicError("音乐候选必须是与扩展名匹配的单音频流")
        channel, rate = int(streams[0]["channels"]), int(streams[0]["sample_rate"])
        duration = float(streams[0].get("duration", fmt.get("duration")))
        if not math.isfinite(duration) or not 0 < duration <= MAX_SECONDS or not 1 <= channel <= 2 or not 8000 <= rate <= 192000:
            raise MusicError("音乐候选时长、声道数或采样率超出支持范围")
        decoder = ffmpeg_bin()
        need(decoder, "需要 FFmpeg 检查音频可完整解码")
        subprocess.run([decoder, "-v", "error", "-xerror", "-nostdin", "-protocol_whitelist", "file",
                        "-format_whitelist", _AUDIO_FORMATS[suffix], "-i", str(path), "-map", "0:a:0",
                        "-f", "null", "-"], capture_output=True, timeout=45, check=True)
        return duration, channel, rate
    except (OSError, TypeError, KeyError, ValueError, subprocess.SubprocessError) as exc:
        raise MusicError("无法验证音频格式与时长，请检查文件是否完整，或导出为普通 WAV/FLAC") from exc


def inspect_bytes(data, suffix):
    need(isinstance(data, bytes) and 0 < len(data) <= MAX_AUDIO and suffix in _AUDIO_FORMATS, "候选音频大小或格式无效")
    match = (data[:4] in (b"RIFF", b"RF64") and data[8:12] == b"WAVE" if suffix == ".wav"
             else data.startswith(b"fLaC") if suffix == ".flac"
             else data.startswith(b"ID3") or (len(data) >= 4 and data[0] == 0xff and data[1] & 0xe0 == 0xe0))
    need(match, "音乐候选的文件签名与扩展名不匹配")
    # Probe an immutable private copy, not an arbitrary user-controlled URL or
    # a concurrently edited source. Keep temp outside media/catalog folders.
    with tempfile.TemporaryDirectory(prefix="ai-studio-music-") as folder:
        stage = Path(folder) / ("probe" + suffix)
        stage.write_bytes(data)
        duration, channels, sample_rate = _probe(stage, suffix)
    return {"duration": duration, "channels": channels, "sample_rate": sample_rate,
            "sha256": hashlib.sha256(data).hexdigest(), "size": len(data)}


def validate_start(row, cid):
    need(row is not None and row.get("candidate_id") == cid and row.get("mode") in MODES
         and isinstance(row.get("route_id"), str) and row["route_id"] in {"imported", *ROUTES}, "音乐候选不存在或尝试记录无效")
    if row["route_id"] != "imported":
        digest(row.get("recipe_sha256"))
        digest(row.get("intent_sha256"))
    return row


def validate_result(row, cid):
    need(row is not None and row.get("candidate_id") == cid and row.get("state") in ("ready", "failed", "abandoned"),
         "音乐候选结果记录无效")
    if row["state"] == "ready":
        path = row.get("relpath")
        need(isinstance(path, str) and candidate_path(cid, Path(path).suffix) == path,
             "音乐候选结果路径无效")
        digest(row.get("sha256"))
        duration = row.get("duration")
        need(type(duration) in (float, int) and 0 < duration <= MAX_SECONDS, "音乐候选结果时长无效")
    return row
