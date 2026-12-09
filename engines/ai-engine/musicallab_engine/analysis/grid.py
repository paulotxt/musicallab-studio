"""Beat grid arithmetic (ADR-018): tempo and meter from beat/downbeat times, and validation of a
grid edited by the user. Pure functions, no torch."""

from __future__ import annotations

from collections import Counter
from collections.abc import Sequence

import numpy as np

MAX_BEATS = 20_000          # 30 min at 600 BPM is 18 000
MIN_INTERVAL_S = 0.1        # 600 BPM
MIN_BPM, MAX_BPM = 30.0, 300.0
DEFAULT_BEATS_PER_BAR = 4


class GridError(ValueError):
    pass


def tempo_bpm(beats: Sequence[float]) -> float | None:
    """Mean of the inter-beat intervals within 15 % of the median: robust to a few missed or
    extra beats, and the mean cancels the 20 ms frame rounding of each detected beat."""
    if len(beats) < 2:
        return None
    intervals = np.diff(np.asarray(beats, dtype=np.float64))
    intervals = intervals[intervals > 0]
    if intervals.size == 0:
        return None
    median = float(np.median(intervals))
    kept = intervals[np.abs(intervals - median) <= 0.15 * median]
    return float(60.0 / kept.mean())


def beats_per_bar(beats: Sequence[float], downbeats: Sequence[float]) -> int:
    """Most common number of beats between consecutive downbeats (2..12), else 4."""
    if len(downbeats) < 2 or len(beats) < 2:
        return DEFAULT_BEATS_PER_BAR
    b = np.asarray(beats, dtype=np.float64)
    counts = []
    for start, end in zip(downbeats[:-1], downbeats[1:], strict=True):
        n = int(np.count_nonzero((b >= start - 1e-6) & (b < end - 1e-6)))
        if 2 <= n <= 12:
            counts.append(n)
    if not counts:
        return DEFAULT_BEATS_PER_BAR
    return Counter(counts).most_common(1)[0][0]


def validate(beats: Sequence[float], downbeats: Sequence[float], duration_s: float) -> tuple[list[float], list[float]]:
    """Sorted, finite, inside the song, at least MIN_INTERVAL_S apart; downbeats are beats."""
    if len(beats) > MAX_BEATS or len(downbeats) > MAX_BEATS:
        raise GridError(f"No máximo {MAX_BEATS} batidas")
    b = np.asarray(beats, dtype=np.float64)
    d = np.asarray(downbeats, dtype=np.float64)
    if not (np.isfinite(b).all() and np.isfinite(d).all()):
        raise GridError("Batidas com valor inválido")
    if b.size and (b[0] < 0 or b[-1] > duration_s + 1e-3):
        raise GridError("Batidas fora da música")
    if b.size > 1 and np.diff(b).min() < MIN_INTERVAL_S - 1e-9:
        raise GridError("Batidas fora de ordem ou próximas demais (mínimo 100 ms)")
    if d.size and not np.all(np.min(np.abs(d[:, None] - b[None, :]), axis=1) < 1e-4):
        raise GridError("Todo tempo forte precisa ser uma batida")
    if d.size > 1 and np.diff(d).min() <= 0:
        raise GridError("Tempos fortes fora de ordem")
    return [round(float(x), 6) for x in b], [round(float(x), 6) for x in d]


def clean(beats: Sequence[float], downbeats: Sequence[float], duration_s: float) -> tuple[list[float], list[float]]:
    """Model output -> a valid grid: inside the song, sorted, beats at least MIN_INTERVAL_S apart
    (a closer one is dropped), each downbeat snapped to its nearest kept beat."""
    kept: list[float] = []
    for t in sorted(float(x) for x in beats if np.isfinite(x) and 0 <= x <= duration_s):
        if not kept or t - kept[-1] >= MIN_INTERVAL_S:
            kept.append(t)
    snapped: list[float] = []
    if kept:
        arr = np.asarray(kept)
        for t in downbeats:
            if np.isfinite(t):
                nearest = float(arr[int(np.argmin(np.abs(arr - t)))])
                if not snapped or nearest > snapped[-1]:
                    snapped.append(nearest)
    return validate(kept, snapped, duration_s)


def summary(beats: Sequence[float], downbeats: Sequence[float]) -> dict[str, object]:
    bpm = tempo_bpm(beats)
    return {
        "bpm": round(bpm, 2) if bpm is not None else None,
        "beats_per_bar": beats_per_bar(beats, downbeats),
    }
