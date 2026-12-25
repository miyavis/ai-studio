"""Sidecars are derived from the approved timeline, not shot narration strings."""
from __future__ import annotations


def _srt(ms):
    hours, ms = divmod(ms, 3600000)
    minutes, ms = divmod(ms, 60000)
    seconds, ms = divmod(ms, 1000)
    return f"{hours:02d}:{minutes:02d}:{seconds:02d},{ms:03d}"


def _lrc(ms):
    minutes, remainder = divmod((ms + 5) // 10, 6000)
    seconds, centiseconds = divmod(remainder, 100)
    return f"[{minutes:02d}:{seconds:02d}.{centiseconds:02d}]"


def subtitle_documents(timeline, title):
    """Return bytes only; caller keeps existing staged-publication/approval guards."""
    title = str(title).splitlines()
    clean_title = (title[0] if title else "").replace("[", "").replace("]", "")[:512]
    srt, lrc = [], [f"[ti:{clean_title}]", ""]
    for index, cue in enumerate(timeline["captions"], 1):
        start, end, text = cue["start_ms"], cue["end_ms"], cue["text"]
        srt.extend([str(index), f"{_srt(start)} --> {_srt(end)}", text, ""])
        lrc.append(_lrc(start) + text)
    cuts = ["镜号\t起\t止\t时长\t起帧\t止帧(不含)"]
    for shot in timeline["shots"]:
        cuts.append(f"{shot['shot_id']}\t{shot['start_seconds']:.6f}\t"
                    f"{shot['end_seconds']:.6f}\t{shot['duration']:.6f}\t"
                    f"{shot['start_frame']}\t{shot['end_frame']}")
    return {name: ("\n".join(rows) + ("\n" if rows else "")).encode("utf-8")
            for name, rows in (("字幕.srt", srt), ("MV同步歌词.lrc", lrc), ("分镜切点表.txt", cuts))}
