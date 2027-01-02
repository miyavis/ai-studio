"""Optional offline ASR process. Only an explicit on-disk CTranslate2 model."""
from __future__ import annotations

import json
import os
from pathlib import Path
import sys
import tempfile


def main(argv=None):
    args = sys.argv[1:] if argv is None else argv
    if len(args) != 3:
        raise SystemExit("local_asr requires model directory, PCM WAV and output path")
    model, pcm, destination = map(Path, args)
    if not model.is_dir() or not all((model / name).is_file() for name in ("config.json", "model.bin", "tokenizer.json")):
        raise SystemExit("an installed faster-whisper local model directory is required")
    if not pcm.is_file():
        raise SystemExit("local ASR requires an existing PCM WAV file")
    os.environ.update(HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1", HF_DATASETS_OFFLINE="1")
    try:
        from faster_whisper import WhisperModel
        engine = WhisperModel(str(model.resolve()), device="cpu", compute_type="int8", local_files_only=True)
        segments, _ = engine.transcribe(str(pcm.resolve()), beam_size=3, vad_filter=True,
                                        condition_on_previous_text=False)
        found = []
        for seg in segments:
            text = " ".join(seg.text.split())
            if not text:
                continue
            found.append({"start_seconds": seg.start, "end_seconds": seg.end, "text": text})
            if len(found) > 512:
                raise SystemExit("local ASR exceeds bounded segment count")
        payload = json.dumps(found, ensure_ascii=False, allow_nan=False)
    except Exception as exc:
        raise SystemExit(f"local ASR failed ({type(exc).__name__}): {exc}") from exc
    with tempfile.TemporaryDirectory(dir=destination.parent) as folder:
        staged = Path(folder) / "segments.json"
        staged.write_text(payload, encoding="utf-8")
        staged.replace(destination)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
