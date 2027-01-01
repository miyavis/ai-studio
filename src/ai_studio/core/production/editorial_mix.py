"""Pinned, externally authored full-mix acceptance for frozen comic picture.

Source use, panning and the two actual listening observations are attestations,
not machine proof that a particular signal can be separated from a mix.
"""
from __future__ import annotations

from array import array
import hashlib
import json
from pathlib import Path
import sys
import wave

from ai_studio.core.asset_tasks.ledger import storage
from ai_studio.core.director.dialogue import _AUDIO_FORMATS
from . import pipeline as p
from .director_phase import DIRECTOR_DIR, PROJECT_CLAIM, selected_attempts, settings

KIND = "editorial-complete-mix"
_RATE = 48_000
_MAX_AUDIO = 256 << 20
_MAX_TOTAL = 512 << 20
_MAX_RECORD = 256 << 10
_MAX_PICTURE = 4 << 30
# Separate, bounded aggregate for current editorial evidence; ordinary delivery limits do not change.
VIEW_BUDGET = _MAX_PICTURE + _MAX_TOTAL + 2 * _MAX_RECORD


def _need(ok, msg):
    if not ok:
        raise p.Blocked(msg)


def _keys(value, *keys):
    _need(type(value) is dict and set(value) == set(keys), "invalid complete-mix fields")


def _note(value, maximum=2048):
    return isinstance(value, str) and len(value) <= maximum and bool(value.strip())


def _receipt(pid, mid):
    return f"{DIRECTOR_DIR}/editorial_mixes/{p._id(pid,64,'plan ID')}/{p._id(mid,64,'mix ID')}.json"


def _pin(src):
    path = storage.relative(src["path"])
    _need(path == src["path"] and Path(path).suffix.lower() in _AUDIO_FORMATS,
          "expected a project-relative audio source")
    return {"path": path, "sha256": p._id(src["sha256"], 64, "audio SHA-256")}


def _pcm_peak(raw, width):
    if width == 3:
        # Sign extend a 24-bit sample into the high bytes of an int32.
        padded = bytearray(len(raw) // 3 * 4)
        for offset in range(3):
            padded[offset+1::4] = raw[offset::3]
        raw, shift = padded, 8
    else:
        shift = 0
    values = array("h" if width == 2 else "i")
    values.frombytes(raw)
    if sys.byteorder == "big":
        values.byteswap()
    return max(abs(min(values)), abs(max(values))) >> shift


def _fingerprints(root, pins, master, frames, *, measure=False, reserve=None):
    # A repeated source can serve many cues without repeatedly hashing its bytes.
    seen, budget, measured = {}, _MAX_TOTAL, None
    for pin in [master, *pins]:
        path, digest = pin["path"], pin["sha256"]
        key = path.casefold()
        if key in seen:
            _need(seen[key] == digest, "one source has conflicting hashes")
            continue
        seen[key] = digest
        version = storage.version(root, path)
        size = version[2]
        _need(0 < size <= min(_MAX_AUDIO, budget), "audio evidence exceeds bounded read budget")
        passes = 2 if path == master["path"] and measure else 1
        _need(passes * size <= budget, "complete mix decode exceeds read budget")
        budget -= passes * size
        if reserve is not None:
            for _ in range(passes):
                reserve(path, size)
        with storage.verified_read(root, path, version, single_link=True) as stream:
            h, count = hashlib.sha256(), 0
            while chunk := stream.read(1 << 20):
                count += len(chunk)
                _need(count <= size, "audio source grew while hashing")
                h.update(chunk)
            _need(count == size and h.hexdigest() == digest, "audio file missing, changed or wrong SHA-256")
            if path == master["path"] and measure:
                stream.seek(0)
                try:
                    with wave.open(stream, "rb") as wav:
                        n, width = wav.getnframes(), wav.getsampwidth()
                        _need(wav.getnchannels() == 2 and wav.getframerate() == _RATE and
                              wav.getcomptype() == "NONE" and width in (2, 3, 4) and n == frames * 2000,
                              "full mix must be frame-exact 48 kHz, stereo integer PCM WAV")
                        remain, peak = n, 0
                        while remain:
                            got = min(remain, 32_768)
                            block = wav.readframes(got)
                            _need(len(block) == got * 2 * width, "truncated complete-mix PCM")
                            peak = max(peak, _pcm_peak(block, width))
                            remain -= got
                        fullscale = 1 << (width * 8 - 1)
                        _need(0 < peak < fullscale - 1, "complete mix is silent or reaches digital full scale")
                        measured = {"rate": _RATE, "channels": 2, "samples": n,
                                    "sample_width": width, "sample_peak": peak}
                except (wave.Error, EOFError) as exc:
                    raise p.Blocked("invalid complete-mix WAV") from exc
    return measured



def _picture_files(root, plan, shots, proofs, *, reserve=None, media_digest=None):
    """Re-read the selected media, original results, visual GO and editorial inputs without launching tools."""
    pins, allowance = {}, _MAX_PICTURE
    def read(rel, expected=None, *, document=False):
        nonlocal allowance
        rel = storage.relative(rel)
        if rel in pins and not document:
            _need(expected is None or pins[rel] == expected, "conflicting visual pins")
            return
        before = storage.version(root, rel)
        size = before[2]
        _need(len(pins) < 2048 and 0 < size <= min(allowance, (8 << 20) if document else (1 << 30)),
              "complete-mix picture evidence exceeds read limits")
        allowance -= size
        if reserve is not None:
            reserve(rel, size)
        if not document and media_digest is not None:
            _need(storage.checked(root,rel).stat().st_nlink == 1, "picture must be independently stored")
            actual = media_digest(rel,size)
            _need(storage.version(root,rel) == before and storage.checked(root,rel).stat().st_nlink == 1
                  and (expected is None or actual == expected), "visual source changed")
            pins[rel] = actual
            return
        with storage.verified_read(root, rel, before, single_link=True) as stream:
            if document:
                raw = stream.read(size + 1)
                _need(len(raw) == size, "visual document changed")
                actual = p._sha(raw)
            else:
                actual, count = hashlib.sha256(), 0
                while chunk := stream.read(1 << 20):
                    count += len(chunk)
                    _need(count <= size, "visual source grew")
                    actual.update(chunk)
                _need(count == size, "visual source changed")
                actual = actual.hexdigest()
        _need((expected is None or actual == expected) and pins.get(rel, actual) == actual, "visual bytes changed")
        pins[rel] = actual
        return json.loads(raw) if document else None

    def media(pin):
        read(pin["path"], p._id(pin["sha256"], 64, "visual SHA-256"))

    pid = plan["plan_id"]
    for row, take, proof in zip(plan["shots"], shots, proofs):
        sid, aid = take["shot_id"], take["attempt_id"]
        source_pid = (take.get("adoption") or {}).get("source_plan_id", pid)
        media(take["artifact"])
        media(row["route"]["director_source"])
        if "adoption" in take:
            from .still_adoption import _path
            manifest = read(_path(pid), document=True)
            _need(manifest["adoption_id"] == take["adoption"]["adoption_id"], "video adoption changed")
            entry = next((e for e in manifest["entries"] if e["shot_id"] == sid), None)
            _need(entry and entry["source_plan_id"] == source_pid and entry["attempt_id"] == aid, "adopted take changed")
            read(f"output/production/reviews/{source_pid}/approval.json", entry["source_approval_sha256"])
            read(f"output/production/reviews/{pid}/approval.json", entry["target_approval_sha256"])
            for name in ("started", "dispatch", "submitted", "result"):
                read(f"output/production/attempts/{source_pid}/{sid}/{aid}/{name}.json",entry[name+"_sha256"])
            qc = f"output/production/video_visual_qc/{source_pid}/{sid:02d}-{aid}.json"
            if storage.checked(root,qc).exists():
                read(qc)
        else:
            media(proof)
            layer = take.get("layer")
            parent = layer["parent_attempt_id"] if layer else aid
            result = read(f"output/production/attempts/{pid}/{sid}/{parent}/result.json",document=True)
            media(result["receipt"]["artifact"])
            if layer:
                read(f"output/production/layer_candidates/{pid}/{sid}/{aid}.json", p._sha(p._bytes(layer)))
                if layer["kind"] == "editorial-replacement":
                    media(layer["parent_artifact"])
                    media(layer["still"])
                    media(layer["spec"]["artifact"])
                    for pin in layer["spec"]["sources"]:
                        media(pin)
                else:
                    from .layer_candidates import output_base
                    rel = output_base(sid,layer["layer_id"]) + "/apply.json"
                    apply = read(rel, layer["apply_sha256"], document=True)
                    for key in ("candidate", "mask", "overlay"):
                        media(apply["recipe"][key])
    return [{"path":path,"sha256":pins[path]} for path in sorted(pins)]


def _true_peak(root, master):
    # Pin and stage the exact WAV outside the project so FFmpeg never opens a mutable source path.
    import tempfile
    from ai_studio.core.soundtrack.mixer import _loudness
    with tempfile.TemporaryDirectory(prefix="ai-studio-editorial-loudness-") as tmp:
        path = Path(tmp) / "mix.wav"
        ver = storage.version(root, master["path"])
        _need(0 < ver[2] <= _MAX_AUDIO, "invalid WAV size")
        with storage.verified_read(root, master["path"], ver, single_link=True) as source, path.open("xb") as dest:
            h, count = hashlib.sha256(), 0
            while chunk := source.read(1 << 20):
                count += len(chunk)
                _need(count <= ver[2], "mix changed during true-peak scan")
                h.update(chunk)
                dest.write(chunk)
        _need(count == ver[2] and h.hexdigest() == master["sha256"], "wrong master for true-peak scan")
        report = _loudness(path)
        _need(isinstance(report["true_peak_dbtp"], (float,int)) and report["true_peak_dbtp"] < 0,
              "complete mix requires positive true-peak headroom")
        return report


def _body(root, plan, shots, proofs, spec, track, *, measure=False, reserve=None, media_digest=None):
    _keys(spec, "mix", "cues", "dialogue", "review")
    _keys(spec["mix"], "path", "sha256")
    master = _pin(spec["mix"])
    _need(master["path"].lower().endswith(".wav"), "complete mix must be a PCM WAV")
    review = spec["review"]
    _keys(review, "listened", "reviewer", "notes", "independent_listener", "independent_notes")
    _need(review["listened"] is True and
          all(_note(review[k], 128) for k in ("reviewer", "independent_listener")) and
          review["reviewer"].strip().casefold() != review["independent_listener"].strip().casefold() and
          all(_note(review[k]) for k in ("notes", "independent_notes")) and
          review["notes"].strip().casefold() != review["independent_notes"].strip().casefold(),
          "two distinct actual listeners and independent observations are required")
    rows = plan["shots"]
    _need(0 < len(rows) <= 256 and len(shots) == len(proofs) == len(rows), "complete visual proof required")
    _need(all(s["shot_id"] == row["shot_id"] for s,row in zip(shots, rows)),
          "picture selection does not match full plan")
    dialogue, cursor = [], 0
    declarations = spec["dialogue"]
    _need(type(declarations) is list and len(declarations) <= len(rows), "invalid dialogue placements")
    for row in rows:
        sid, timing = row["shot_id"], row["route"]["timing"]
        _need(timing["fps"] == 24 and timing["start_frame"] == cursor and
              type(timing["end_frame"]) is int and cursor < timing["end_frame"] <= 3600*24,
              "expected a complete 24 fps comic timeline")
        cursor = timing["end_frame"]
        design = row.get("dialogue") or {}
        audio = design.get("audio")
        if not audio:
            continue
        i = len(dialogue)
        _need(i < len(declarations), "approved voice omitted from complete mix")
        d = declarations[i]
        _keys(d, "shot_id", "sha256", "start_sample", "pan")
        pin = _pin(audio)
        _need(audio.get("approved") is True and type(d["shot_id"]) is int and d["shot_id"] == sid and
              pin["sha256"] == d["sha256"] and d["pan"] in ("stereo", "left", "right") and
              type(d["start_sample"]) is int and 0 <= d["start_sample"] and
              d["start_sample"] + round(audio["duration_seconds"] * _RATE) <= timing["frames"] * 2000,
              "dialogue placement is not bound to approved audio and shot frame window")
        _need(d["start_sample"] == 0 or (design.get("mode") == "voiceover" and design.get("mouth_visible") is False),
              "visible or synchronized dialogue cannot move outside approved lip sync")
        _need(all(d["start_sample"] + round(w["end_seconds"] * _RATE) <= timing["frames"] * 2000
                  for w in design.get("windows", [])), "shifted speech window exceeds selected shot")
        dialogue.append({**d, "path":pin["path"], "source_offset_seconds":audio["offset_seconds"],
                         "source_duration_seconds":audio["duration_seconds"], "windows":design.get("windows", [])})
    _need(len(dialogue) == len(declarations), "extra or duplicate dialogue placement")
    cues = spec["cues"]
    _need(type(cues) is list and len(cues) <= 256 and (dialogue or cues), "no or excessive mix sources")
    music_pins = set()
    voice_hashes = {voice["sha256"] for voice in dialogue}
    for cue in cues:
        _keys(cue, "kind", "path", "sha256", "rights", "start_frame", "end_frame")
        pin = _pin(cue)
        _need(cue["kind"] in ("music", "sfx", "ambience") and cue["rights"] in ("original", "licensed") and
              type(cue["start_frame"]) is type(cue["end_frame"]) is int and
              0 <= cue["start_frame"] < cue["end_frame"] <= cursor, "invalid cue source, rights or frame range")
        _need(pin["sha256"] not in voice_hashes, "approved dialogue cannot also be a cue source")
        if cue["kind"] == "music":
            music_pins.add((pin["path"], pin["sha256"]))
    expected_music = set() if track is None else {(track["relpath"],track["sha256"])}
    _need(music_pins == expected_music, "music cues must match the currently approved instrumental")
    pins = [_pin(item) for item in [*dialogue, *cues]]
    _need(all(item["path"].casefold() != master["path"].casefold() and item["sha256"] != master["sha256"] for item in pins),
          "complete master cannot serve as its own source")
    metrics = _fingerprints(root, pins, master, cursor, measure=measure, reserve=reserve)
    return {"schema_version":1, "kind":KIND, "basis":"externally-authored-source-declaration-and-dual-listening",
            "plan_id":plan["plan_id"], "selection_sha256":p._sha(p._bytes(shots)),
            "visual_review_sha256":p._sha(p._bytes(proofs)), "frames":cursor, "fps":24,
            "approved_track":track, "approved_dialogue":dialogue, "spec":spec,
            "picture_files":_picture_files(root,plan,shots,proofs,reserve=reserve,media_digest=media_digest)}, metrics


def _binding(body, mid):
    return {"kind":KIND, "mix_id":mid, "plan_id":body["plan_id"], **body["spec"]["mix"],
            "frames":body["frames"], "duration_seconds":body["frames"]/24,
            "dialogue_start_samples":{str(row["shot_id"]):row["start_sample"] for row in body["approved_dialogue"]}}


def _read_receipt(root, pid, mid, *, reserve=None):
    rel = _receipt(pid, mid)
    before = storage.version(root, rel)
    _need(0 < before[2] <= _MAX_RECORD, "invalid mix receipt size")
    if reserve is not None:
        reserve(rel, before[2])
    with storage.verified_read(root, rel, before, single_link=True) as stream:
        raw = stream.read(before[2] + 1)
        _need(len(raw) == before[2], "mix receipt changed while reading")
    record = json.loads(raw)
    _need(p._bytes(record) == raw and p._sha(raw) == mid, "mix approval receipt changed")
    return record


def historical(root, plan, shots, proofs, binding, *, reserve=None):
    """Validate the frozen receipt for a historical master, not current source availability."""
    mid = binding["mix_id"]
    record = _read_receipt(root, plan["plan_id"], mid, reserve=reserve)
    _need(record["schema_version"] == 1 and record["kind"] == KIND and record["plan_id"] == plan["plan_id"]
          and record["selection_sha256"] == p._sha(p._bytes(shots))
          and record["visual_review_sha256"] == p._sha(p._bytes(proofs))
          and record["frames"] == plan["shots"][-1]["route"]["timing"]["end_frame"]
          and binding == _binding(record, mid), "historical mix receipt does not match this export")


def require(root, plan, shots, proofs, mid, track, *, reserve=None, media_digest=None):
    """Verify source/master bytes, picture, approved voices and the exact listener receipt."""
    record = _read_receipt(root, plan["plan_id"], mid, reserve=reserve)
    body, observed_pcm = _body(root, plan, shots, proofs, record["spec"], track, measure=True, reserve=reserve, media_digest=media_digest)
    loud = record.get("loudness")
    _keys(loud, "true_peak_dbtp", "integrated_lufs", "loudness_method")
    _need(loud["loudness_method"] == "ffmpeg-ebur128-true-peak" and type(loud["true_peak_dbtp"]) in (int, float)
          and loud["true_peak_dbtp"] < 0 and p._bytes(record) == p._bytes(body | {"pcm":observed_pcm, "loudness":loud}), "mix approval does not match this audiovisual selection")
    return _binding(body, mid)


def register(project_dir, plan_id, selection, spec):
    """Record an explicit full-file listening review. This does not change the frozen project."""
    from ai_studio.core import soundtrack
    from .director_compose import _comic_track
    root = storage.root_path(project_dir)
    def evaluate(*, measure=False):
        _, proj, plan = p._context(root, _reuse_asset_snapshot=True)
        _need(proj["production"]["kind"] == "comic" and (settings(proj) or {}).get("phase") == "video"
              and proj.get("compose",True) is True and not soundtrack.enabled(proj),
              "external full mix requires approved comic video; enabled soundtrack flow is not replaceable")
        p._match(plan, plan_id)
        p._review(root,plan,"check")
        proofs = []
        shots = selected_attempts(root,proj,plan,selection,"video",{},visual_proofs=proofs)
        return _body(root,plan,shots,proofs,spec,_comic_track(root,proj),measure=measure)
    with storage.claim(root,PROJECT_CLAIM,create=True) as acquired:
        _need(acquired,"project is busy")
        body, tech = evaluate(measure=True)
        loudness = _true_peak(root, spec["mix"])
        raw = p._bytes(body | {"pcm":tech, "loudness":loudness})
        _need(len(raw) <= _MAX_RECORD, "mix receipt exceeds limit")
        mid = p._sha(raw)
        def guard():
            current, _ = evaluate()
            _need(current == body, "mix inputs changed during acceptance")
        storage.publish(root,_receipt(plan_id,mid),raw,guard=guard)
    return {"status":"approved", **_binding(body,mid), "pcm":tech, "loudness":loudness}
