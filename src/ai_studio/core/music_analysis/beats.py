"""Bounded waveform-onset and periodicity measurement, without filling missing beats."""
from __future__ import annotations

from array import array
import math
from statistics import median


_HOP_SECONDS = 0.01
_MIN_ONSETS = 5
_MAX_ONSETS = 6000


def _envelope(samples: array, rate: int):
    hop = rate // 100
    energy = []
    flux = []
    prior = 0
    for start in range(0, len(samples), hop):
        chunk = samples[start:start + hop]
        if len(chunk) < hop:
            break
        squares = sum(x * x for x in chunk)
        diff = (chunk[0] - prior) ** 2 + sum((x - y) ** 2 for x, y in zip(chunk, chunk[1:]))
        prior = chunk[-1]
        rms = math.sqrt(squares / hop) / 32768
        treble = math.sqrt(diff / hop) / 65536
        energy.append(rms)
        flux.append(math.log1p(rms * 100) + 0.35 * math.log1p(treble * 100))
    return energy, [max(0., value - max(flux[max(0, i - 2):i], default=0.))
                    for i, value in enumerate(flux)]


def _find_onsets(energy, novelty):
    if not energy or max(energy) < 0.001:
        return [], "silent_or_very_quiet"
    baseline = median(novelty)
    deviation = median(abs(v - baseline) for v in novelty)
    threshold = max(0.18, baseline + 6 * deviation)
    peaks = []
    for i, value in enumerate(novelty):
        if (value >= threshold and energy[i] >= 0.003 and
                value >= max(novelty[max(0, i - 2):i + 3])):
            # Keep the strongest local attack rather than doubling one click.
            if peaks and i - peaks[-1][0] < 10:
                if novelty[peaks[-1][0]] < value:
                    peaks[-1] = (i, value)
            else:
                peaks.append((i, value))
    return [i for i, _ in peaks[:_MAX_ONSETS]], None


def _periodic(events):
    n = len(events)
    occupied = set(events)
    tolerant = {i + d for i in events for d in (-2, -1, 0, 1, 2)}
    scores = {}
    for lag in range(27, 101):  # estimated tempo from 60–222 BPM
        eligible = [i for i in events if i + lag <= events[-1] + 2]
        scores[lag] = sum(i + lag in tolerant for i in eligible) / max(n, 1)
    best = max(scores.values())
    # Prefer the shortest near-equivalent peak. This is an estimated pulse,
    # not proof of musical meter/downbeats; no missing beats are interpolated.
    lag = min(k for k, v in scores.items() if v >= best * .97)
    # Refine the integer lag from actual paired attack distances. Use a
    # fractional mean so 90 BPM (66/67 analysis hops) does not progressively
    # drift off the measured attacks during a full song.
    gaps = []
    for i in events:
        for delta in range(-3, 4):
            if i + lag + delta in occupied:
                gaps.append(lag + delta)
    period = math.fsum(gaps) / len(gaps) if gaps else float(lag)
    def distance(value, phase):
        residual = abs(value % period - phase)
        return min(residual, period - residual)
    phases = range(max(1, math.ceil(period)))
    phase = max(phases, key=lambda x: sum(distance(i, x) <= 2.5 for i in events))
    aligned = [i for i in events if distance(i, phase) <= 2.5]
    coverage = len(aligned) / n
    ambiguity = any(abs(k - 2 * period) <= 3 and v >= best * .9 for k, v in scores.items())
    confidence = min(best, coverage)
    return period, aligned, confidence, ambiguity


def measure(samples: array, rate: int, source_duration: float):
    """Measure attacks and a plausible steady pulse using real waveform only."""
    energy, novelty = _envelope(samples, rate)
    onsets, warning = _find_onsets(energy, novelty)
    info = {"bpm": None, "confidence": 0., "confidence_basis": "periodicity-and-phase-support-heuristic",
            "onset_count": len(onsets), "beat_count": 0, "method": "pcm-energy-attacks-10ms"}
    if warning or len(onsets) < _MIN_ONSETS:
        return info, [], [warning or "insufficient_repeated_attacks"]
    lag, aligned, confidence, ambiguous = _periodic(onsets)
    info["confidence"] = round(confidence, 3)
    if confidence < .58:
        return info, [], ["no_reliable_steady_pulse"]
    markers = []
    frames = set()
    end_frame = math.floor(source_duration * 24 + .5)
    for onset in aligned:
        t = round(onset * _HOP_SECONDS, 3)
        frame = math.floor(t * 24 + .5)
        if t < source_duration and 0 <= frame < end_frame and frame not in frames:
            frames.add(frame)
            markers.append({"time": t, "label": f"实测攻击点/估测节拍 {len(markers)+1}", "kind": "beat"})
    if len(markers) < _MIN_ONSETS:
        return info, [], ["insufficient_in_range_beats"]
    info.update(bpm=round(6000 / lag, 2), beat_count=len(markers))
    return info, markers, (["possible_half_double_tempo_ambiguity"] if ambiguous else [])
