"""Chord labels, key and key changes (Phase 06). Pure numpy, no model.

Chord labels are Harte-style, as lv-chordia writes them: "N", "C:maj", "A:min7", "G:maj/3",
"F#:hdim7", "C:sus4(b7)". Roots use the spelling C C# D Eb E F F# G Ab A Bb B; the UI respells
them for the key.

Key: Krumhansl-Kessler profiles correlated with a pitch-class histogram built from the detected
chords (chord tones weighted by duration, bass note counted once more). Chords are far cleaner
evidence than raw chroma, because the chord model already separated harmony from melody and
drums. Key changes: the same correlation on a sliding window, smoothed by Viterbi over the 24 keys
with a fixed switch cost, so a key needs sustained evidence to change.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np

ROOTS = {"C": 0, "C#": 1, "Db": 1, "D": 2, "D#": 3, "Eb": 3, "E": 4, "F": 5, "F#": 6, "Gb": 6, "G": 7,
         "G#": 8, "Ab": 8, "A": 9, "A#": 10, "Bb": 10, "B": 11, "Cb": 11}
PC_NAMES = ("C", "C#", "D", "Eb", "E", "F", "F#", "G", "Ab", "A", "Bb", "B")

# Intervals (semitones above the root) of every quality the "submission" vocabulary can output.
QUALITIES: dict[str, tuple[int, ...]] = {
    "maj": (0, 4, 7), "min": (0, 3, 7), "dim": (0, 3, 6), "aug": (0, 4, 8),
    "sus2": (0, 2, 7), "sus4": (0, 5, 7), "sus4(b7)": (0, 5, 7, 10),
    "7": (0, 4, 7, 10), "maj7": (0, 4, 7, 11), "min7": (0, 3, 7, 10),
    "dim7": (0, 3, 6, 9), "hdim7": (0, 3, 6, 10),
    "9": (0, 4, 7, 10, 2), "maj9": (0, 4, 7, 11, 2), "min9": (0, 3, 7, 10, 2),
    "11": (0, 4, 7, 10, 2, 5), "13": (0, 4, 7, 10, 2, 5, 9),
}
DEGREES = {"1": 0, "b2": 1, "2": 2, "b3": 3, "3": 4, "4": 5, "b5": 6, "5": 7, "#5": 8, "b6": 8, "6": 9,
           "b7": 10, "7": 11}

# Krumhansl & Kessler (1982) probe-tone ratings.
MAJOR_PROFILE = np.array([6.35, 2.23, 3.48, 2.33, 4.38, 4.09, 2.52, 5.19, 2.39, 3.66, 2.29, 2.88])
MINOR_PROFILE = np.array([6.33, 2.68, 3.52, 5.38, 2.60, 3.53, 2.54, 4.75, 3.98, 2.69, 3.34, 3.17])

KEY_WINDOW_S = 24.0      # local key evidence: chords within ±12 s
KEY_STEP_S = 1.0
KEY_SWITCH_COST = 6.0    # Viterbi: a change must be worth this much summed correlation
MIN_KEY_SEGMENT_S = 12.0


@dataclass(frozen=True)
class ParsedChord:
    root: int          # pitch class 0-11
    quality: str
    bass: int          # pitch class of the bass note
    pitch_classes: tuple[int, ...]


def parse(label: str) -> ParsedChord | None:
    """None for "N" (no chord) and "X" (unknown). Raises ValueError for anything malformed."""
    if label in ("N", "X"):
        return None
    root_name, sep, rest = label.partition(":")
    if not sep or root_name not in ROOTS:
        raise ValueError(f"bad chord label {label!r}")
    quality, slash, bass_degree = rest.partition("/")
    if quality not in QUALITIES or (slash and bass_degree not in DEGREES):
        raise ValueError(f"bad chord label {label!r}")
    root = ROOTS[root_name]
    pcs = tuple(sorted({(root + i) % 12 for i in QUALITIES[quality]}))
    bass = (root + DEGREES[bass_degree]) % 12 if bass_degree else root
    if bass not in pcs:
        pcs = tuple(sorted({*pcs, bass}))
    return ParsedChord(root=root, quality=quality, bass=bass, pitch_classes=pcs)


def key_name(pc: int, mode: str) -> str:
    return f"{PC_NAMES[pc]}:{'maj' if mode == 'major' else 'min'}"


def _profiles() -> np.ndarray:
    """(24, 12): rows 0-11 major keys C..B, rows 12-23 minor keys C..B; z-scored."""
    rows = [np.roll(MAJOR_PROFILE, k) for k in range(12)] + [np.roll(MINOR_PROFILE, k) for k in range(12)]
    p = np.array(rows, dtype=np.float64)
    return (p - p.mean(axis=1, keepdims=True)) / p.std(axis=1, keepdims=True)


_PROFILES = _profiles()


def correlations(histogram: np.ndarray) -> np.ndarray:
    """Pearson correlation of a 12-bin histogram with the 24 key profiles; zeros if flat."""
    h = np.asarray(histogram, dtype=np.float64)
    sd = h.std()
    if sd < 1e-12:
        return np.zeros(24)
    return _PROFILES @ ((h - h.mean()) / sd) / 12.0


def chord_histogram(chords: list[dict], start: float = -math.inf, end: float = math.inf) -> np.ndarray:
    hist = np.zeros(12)
    for c in chords:
        a, b = max(c["start"], start), min(c["end"], end)
        if b <= a:
            continue
        parsed = parse(c["label"])
        if parsed is None:
            continue
        for pc in parsed.pitch_classes:
            hist[pc] += b - a
        hist[parsed.bass] += b - a
    return hist


def _key_out(index: int, scores: np.ndarray) -> dict:
    order = np.argsort(scores)[::-1]
    best = float(scores[index])
    second = float(max(scores[i] for i in range(len(scores)) if i != index))
    pc, mode = index % 12, "major" if index < 12 else "minor"
    return {
        "key": key_name(pc, mode), "tonic": PC_NAMES[pc], "pc": pc, "mode": mode,
        "score": round(best, 4),
        # How clearly the best key beats the runner-up (0 = tie, 1 = only one key fits).
        "confidence": round(max(0.0, min(1.0, (best - second) / max(1e-9, 1.0 - second))), 4),
        "candidates": [{"key": key_name(int(i) % 12, "major" if i < 12 else "minor"), "score": round(float(scores[i]), 4)}
                       for i in order[:3]],
    }


def _regions_out(chords: list[dict], runs: list[tuple[float, float, int]]) -> list[dict]:
    out = []
    for a, b, idx in runs:
        seg = _key_out(idx, correlations(chord_histogram(chords, a, b)))
        out.append({"start": round(a, 3), "end": round(b, 3), **{x: seg[x] for x in ("key", "tonic", "pc", "mode", "confidence")}})
    return out


def global_key(chords: list[dict], duration: float) -> dict | None:
    """The key the song spends most time in (a modulating song is not averaged into a third key).
    score/confidence/candidates come from the chords inside that key's regions."""
    runs = _key_runs(chords, duration)
    if not runs:
        return None
    total: dict[int, float] = {}
    for a, b, idx in runs:
        total[idx] = total.get(idx, 0.0) + (b - a)
    best = max(total, key=lambda i: total[i])
    hist = sum((chord_histogram(chords, a, b) for a, b, idx in runs if idx == best), np.zeros(12))
    return _key_out(best, correlations(hist))


def key_segments(chords: list[dict], duration: float) -> list[dict]:
    """Key regions over time. One region when the song never changes key."""
    return _regions_out(chords, _key_runs(chords, duration))


def _key_runs(chords: list[dict], duration: float) -> list[tuple[float, float, int]]:
    if duration <= 0 or chord_histogram(chords).sum() <= 0:
        return []
    times = np.arange(0.0, duration, KEY_STEP_S)
    half = KEY_WINDOW_S / 2
    scores = np.array([correlations(chord_histogram(chords, t - half, t + half)) for t in times])  # (T, 24)
    n, k = scores.shape
    dp = scores[0].copy()
    back = np.zeros((n, k), dtype=int)
    for t in range(1, n):
        best_prev = int(np.argmax(dp))
        switch = dp[best_prev] - KEY_SWITCH_COST
        stay = dp >= switch
        back[t] = np.where(stay, np.arange(k), best_prev)
        dp = np.where(stay, dp, switch) + scores[t]
    path = np.zeros(n, dtype=int)
    path[-1] = int(np.argmax(dp))
    for t in range(n - 1, 0, -1):
        path[t - 1] = back[t, path[t]]
    # runs of the same key, then absorb runs shorter than MIN_KEY_SEGMENT_S into a neighbour
    runs: list[list] = []
    for t in range(n):
        end = float(min(duration, times[t] + KEY_STEP_S))
        if runs and runs[-1][2] == path[t]:
            runs[-1][1] = end
        else:
            runs.append([float(times[t]), end, int(path[t])])
    while len(runs) > 1:
        short = [i for i, r in enumerate(runs) if r[1] - r[0] < MIN_KEY_SEGMENT_S]
        if not short:
            break
        i = short[0]
        j = i - 1 if i > 0 else i + 1
        if 0 < i < len(runs) - 1 and runs[i + 1][1] - runs[i + 1][0] > runs[i - 1][1] - runs[i - 1][0]:
            j = i + 1
        runs[j][0], runs[j][1] = min(runs[j][0], runs[i][0]), max(runs[j][1], runs[i][1])
        del runs[i]
        merged: list[list] = []
        for r in runs:
            if merged and merged[-1][2] == r[2]:
                merged[-1][1] = r[1]
            else:
                merged.append(r)
        runs = merged
    # Move each key change onto a chord change (the windowed evidence smears a modulation over
    # +-KEY_WINDOW_S/2): the split that keeps the most chord time diatonic to the key on its side.
    # Pivot chords fit both keys, so ties go to the latest split: the new key starts with the first
    # chord that only fits it.
    for i in range(1, len(runs)):
        left, right = runs[i - 1], runs[i]
        lo, hi = max(left[0], right[0] - half), min(right[1], right[0] + half)
        local = [c for c in chords if c["end"] > lo and c["start"] < hi]
        cands = [c["start"] for c in local if lo < c["start"] < hi]
        if not cands:
            continue
        fits = [(_diatonic_fit(c["label"], left[2]), _diatonic_fit(c["label"], right[2]),
                 min(c["end"], hi) - max(c["start"], lo), c["start"]) for c in local]
        best_s, best = cands[0], -1.0
        for s in cands:
            score = sum(d * (fl if st < s else fr) for fl, fr, d, st in fits)
            if score >= best - 1e-9:
                best_s, best = s, score
        left[1] = right[0] = float(best_s)
    return [(float(a), float(b), int(idx)) for a, b, idx in runs]


MAJOR_SCALE = (0, 2, 4, 5, 7, 9, 11)
MINOR_SCALE = (0, 2, 3, 5, 7, 8, 10, 11)  # natural + harmonic (raised 7th)


def _diatonic_fit(label: str, key_index: int) -> float:
    """Share of the chord's notes inside the key's scale (0-1); "N" fits nothing."""
    parsed = parse(label)
    if parsed is None:
        return 0.0
    tonic = key_index % 12
    scale = {(tonic + i) % 12 for i in (MAJOR_SCALE if key_index < 12 else MINOR_SCALE)}
    return sum(pc in scale for pc in parsed.pitch_classes) / len(parsed.pitch_classes)
