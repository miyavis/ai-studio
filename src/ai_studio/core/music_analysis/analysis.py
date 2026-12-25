"""Real local waveform measurements and explicit timed-transcript proposals."""
from __future__ import annotations

from array import array
import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import wave

from ai_studio.core.asset_tasks.ledger import storage
from ai_studio.core.media.utils import ffmpeg_bin
from ai_studio.core.music.storage import MAX_AUDIO, MAX_SECONDS

from ai_studio.core.music_timeline.model import _ticks, _seconds

from .beats import measure
from .transcript import align_lyrics, import_segments, normalize_segments


RATE = 16000
_FORMATS = {".wav": "wav", ".flac": "flac", ".mp3": "mp3"}


def capabilities():
    return {"ffmpeg": bool(ffmpeg_bin()), "local_asr": importlib.util.find_spec("faster_whisper") is not None,
            "mediakit_cli_detected": shutil.which("mediakit-cli") is not None,
            "mediakit_auto_invoked": False}


def _decode(root, track, work):
    rel = track["relpath"]
    path = storage.checked(root, rel)
    suffix = path.suffix.lower()
    if suffix not in _FORMATS or path.stat().st_nlink != 1:
        raise ValueError("音频候选格式或文件边界无效")
    data = storage.bounded(root, rel, MAX_AUDIO)
    if storage.sha(data) != track["sha256"]:
        raise ValueError("定稿音轨在分析前改变")
    local = work / ("source" + suffix)
    local.write_bytes(data)
    binary = ffmpeg_bin()
    if not binary:
        raise ValueError("需要本机 FFmpeg 解码定稿音轨")
    pcm = work / "analysis.wav"
    try:
        subprocess.run([binary, "-v", "error", "-nostdin", "-n", "-protocol_whitelist", "file",
                        "-f", _FORMATS[suffix], "-i", str(local), "-map", "0:a:0", "-vn",
                        "-ac", "1", "-ar", str(RATE), "-t", str(MAX_SECONDS + 1),
                        "-c:a", "pcm_s16le", str(pcm)],
                       capture_output=True, timeout=90, check=True)
        with wave.open(str(pcm), "rb") as stream:
            if (stream.getnchannels() != 1 or stream.getsampwidth() != 2 or stream.getframerate() != RATE
                    or not 0 < stream.getnframes() <= RATE * (MAX_SECONDS + 1)):
                raise ValueError("PCM 解码参数超出范围")
            decoded_frames = stream.getnframes()
            samples = array("h")
            samples.frombytes(stream.readframes(decoded_frames))
            if len(samples) != decoded_frames:
                raise ValueError("PCM 解码不完整")
            if sys.byteorder != "little":
                samples.byteswap()
    except (OSError, wave.Error, subprocess.SubprocessError) as exc:
        raise ValueError("无法解码定稿音轨为受控本地 PCM") from exc
    decoded_seconds = len(samples) / RATE
    if abs(decoded_seconds - track["duration"]) > .25:
        raise ValueError("解码实际长度与定稿报告不一致，先检查音源")
    return samples, pcm, decoded_seconds


def _local_asr(model, pcm, duration, directory):
    model = Path(model).expanduser()
    if not model.is_dir() or not all((model / name).is_file() for name in ("config.json", "model.bin", "tokenizer.json")):
        raise ValueError("请提供已安装的 faster-whisper CTranslate2 本地目录")
    if not capabilities()["local_asr"]:
        raise ValueError("本机未安装可选 faster-whisper；不下载模型或发送音频")
    output = directory / "recognized.json"
    env = os.environ.copy()
    env.update(HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1", HF_DATASETS_OFFLINE="1")
    try:
        subprocess.run([sys.executable, "-m", "ai_studio.core.music_analysis.local_asr", str(model.resolve()),
                        str(pcm), str(output)], env=env, capture_output=True, timeout=1800, check=True)
        if not output.is_file() or output.stat().st_size > (2 << 20):
            raise ValueError("本地 ASR 输出缺失或超出限制")
        return normalize_segments(json.loads(output.read_bytes()), duration)
    except (OSError, subprocess.SubprocessError, json.JSONDecodeError) as exc:
        raise ValueError("本地离线识别失败；请检查模型和依赖，未自动使用远程服务") from exc


def _frame(value):
    return _ticks(_seconds(value, "分析时间"), 24)


def _phrases(captions, total):
    return [{"id": f"asr_phrase_{i+1:03}", "label": f"识别语段 {i+1}",
             "start_seconds": row["start_seconds"], "end_seconds": row["end_seconds"]}
            for i, row in enumerate(captions)
            if _frame(row["start_seconds"]) < _frame(row["end_seconds"]) <= _frame(total)]


def _sections(captions, total):
    # These are neutral review ranges derived from actual timestamped gaps,
    # not verse/chorus/instrumental claims. Long pause boundaries are observable.
    cuts = [0.]
    last_end = 0.
    for row in captions:
        start, end = row["start_seconds"], row["end_seconds"]
        if start - last_end >= 2 and _frame(cuts[-1]) < _frame(start) < _frame(total):
            cuts.append(start)
        last_end = end
    if total - last_end >= 2 and last_end > 0 and _frame(cuts[-1]) < _frame(last_end) < _frame(total):
        cuts.append(last_end)
    cuts.append(total)
    return [{"id": f"analysis_range_{i+1:03}", "label": f"分析范围 {i+1}（待命名）",
             "start_seconds": start, "end_seconds": end}
            for i, (start, end) in enumerate(zip(cuts, cuts[1:]))]


def propose(root, project, track, *, transcript=None, local_asr_model=None):
    if transcript and local_asr_model:
        raise ValueError("本地字幕和离线 ASR 二选一，避免混合未经审查的时间轴")
    with tempfile.TemporaryDirectory(prefix="studio-audio-analysis-") as folder:
        work = Path(folder)
        samples, pcm, seconds = _decode(root, track, work)
        tempo, markers, warnings = measure(samples, RATE, track["duration"])
        if abs(seconds - track["duration"]) > .04:
            warnings.append("decoded_length_deviation_under_250ms_verify")
        if transcript:
            segments, source = import_segments(root, transcript, track)
            asr = {"status": "provided_timed_transcript", "source": source}
        elif local_asr_model:
            if track["mode"] != "song":
                raise ValueError("器乐主音轨无需语音识别")
            segments = _local_asr(local_asr_model, pcm, track["duration"], work)
            asr = {"status": "local_asr_review_required", "source": {"engine": "faster-whisper-local-only"}}
        else:
            segments = []
            asr = {"status": "not_requested", "source": None}
            if track["mode"] == "song":
                warnings.append("lyrics_timing_requires_local_asr_or_bound_transcript")
    captions, alignment = align_lyrics((project.get("music") or {}).get("lyrics"), segments)
    asr.update(alignment, segment_count=len(segments))
    if alignment["unmatched_segment_indices"] or (
            alignment["authored_lyric_lines"] > alignment["matched_lyric_lines"] and segments):
        warnings.append("unmatched_recognition_or_lyric_lines_review_manually_no_interpolation")
    if (transcript or local_asr_model) and not segments:
        warnings.append("no_timed_speech_recognized")
    warnings.append("section_names_not_inferred")
    proposed = {"sections": _sections(captions, track["duration"]), "markers": markers,
                "phrases": _phrases(captions, track["duration"]), "captions": captions}
    return {"tempo": tempo, "asr": asr, "warnings": warnings, "proposed": proposed,
            "decoded_duration_seconds": seconds}
