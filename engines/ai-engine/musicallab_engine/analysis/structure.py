"""Song structure (Phase 06): section boundaries, and a letter per section; sections that sound
alike share the letter (A, B, C...). Names such as "verse" or "chorus" are not inferred.

Boundaries: Foote novelty (checkerboard kernel on a self-similarity matrix) over blocks of ~0.37 s
of the CQT the chord model already computed. Features: time-stacked chroma (harmony over ~2 s,
mean-centred) and a timbre cepstrum (DCT of the log CQT, standardised). Peaks at least
MIN_SECTION_S apart with prominence >= PEAK_PROMINENCE become boundaries, each moved to the nearest
chord change within SNAP_S, so sections start where the harmony moves.

Letters: each section is described by how long each chord (root + major/minor/other) sounds in it;
sections are grouped by average-linkage clustering on the cosine distance of those histograms,
cut at SAME_SECTION_DISTANCE. Same chord material = same letter; a chorus repeated in another key
gets a different letter.
"""

from __future__ import annotations

import numpy as np

from musicallab_engine.analysis import harmony

FPS = 22050 / 512
BLOCK_S = 0.37
MAX_BLOCKS = 4000
KERNEL_HALF_S = 6.0
MIN_SECTION_S = 8.0
PEAK_PROMINENCE = 0.25
SNAP_S = 2.5
SAME_SECTION_DISTANCE = 0.25
STACK_STEPS = 6  # chroma of the current block and the 5 before it


def _fold_chroma(cqt: np.ndarray) -> np.ndarray:
    """(frames, 288) CQT from F#0 at 36 bins/octave -> (frames, 12) chroma, C = 0."""
    k = np.arange(cqt.shape[1])
    pcs = (np.round(k / 3).astype(int) + 6) % 12
    out = np.zeros((cqt.shape[0], 12), dtype=np.float64)
    for pc in range(12):
        out[:, pc] = cqt[:, pcs == pc].sum(axis=1)
    return out


def _blocks(x: np.ndarray, size: int) -> np.ndarray:
    n = x.shape[0] // size
    if n == 0:
        return x.mean(axis=0, keepdims=True)
    return np.median(x[: n * size].reshape(n, size, -1), axis=1)


def _features(cqt: np.ndarray, size: int) -> np.ndarray:
    import scipy.fft
    from librosa.feature import stack_memory

    chroma = _blocks(np.log1p(100.0 * _fold_chroma(cqt)), size)
    chroma /= np.linalg.norm(chroma, axis=1, keepdims=True) + 1e-9
    stacked = stack_memory(chroma.T, n_steps=STACK_STEPS, mode="edge").T
    stacked = stacked - stacked.mean(axis=0)
    stacked /= np.sqrt((stacked**2).sum(axis=1).mean()) + 1e-9
    ceps = _blocks(scipy.fft.dct(np.log1p(100.0 * cqt.astype(np.float64)), axis=1, norm="ortho")[:, 1:14], size)
    ceps = (ceps - ceps.mean(axis=0)) / (ceps.std(axis=0) + 1e-9)
    return np.hstack([stacked, 0.5 * ceps / np.sqrt(ceps.shape[1])])


def novelty(features: np.ndarray, half: int) -> np.ndarray:
    """Foote novelty, normalised to 0-1 (0 everywhere when nothing changes)."""
    f = features / (np.linalg.norm(features, axis=1, keepdims=True) + 1e-9)
    s = f @ f.T
    g = np.arange(-half, half) + 0.5
    kernel = np.outer(np.sign(g), np.sign(g)) * np.exp(-np.add.outer(g**2, g**2) / (2 * (half / 2) ** 2))
    padded = np.pad(s, half, mode="edge")
    n = len(s)
    out = np.empty(n)
    for i in range(n):
        out[i] = np.sum(kernel * padded[i:i + 2 * half, i:i + 2 * half])
    out = np.maximum(out, 0.0)
    peak = out.max()
    return out / peak if peak > 0 else out


def _chord_vector(chords: list[dict], start: float, end: float) -> np.ndarray:
    """Seconds of each chord class in [start, end): 12 roots x (major, minor, other)."""
    v = np.zeros(36)
    for c in chords:
        a, b = max(c["start"], start), min(c["end"], end)
        if b <= a:
            continue
        parsed = harmony.parse(c["label"])
        if parsed is None:
            continue
        pcs = parsed.pitch_classes
        kind = 0 if (parsed.root + 4) % 12 in pcs else 1 if (parsed.root + 3) % 12 in pcs else 2
        v[parsed.root * 3 + kind] += b - a
    return v


def _contrast(chords: list[dict], t: float) -> float:
    """Cosine distance between the chords of the MIN_SECTION_S before t and after t (0-1)."""
    a, b = _chord_vector(chords, t - MIN_SECTION_S, t), _chord_vector(chords, t, t + MIN_SECTION_S)
    na, nb = np.linalg.norm(a), np.linalg.norm(b)
    return round(1.0 - float(a @ b) / (na * nb), 6) if na > 0 and nb > 0 else 0.0


def _letters(vectors: list[np.ndarray]) -> list[str]:
    from scipy.cluster.hierarchy import fcluster, linkage
    from scipy.spatial.distance import pdist

    n = len(vectors)
    if n == 1:
        return ["A"]
    norms = np.array([np.linalg.norm(v) for v in vectors])
    x = np.array([v / w if w > 0 else v for v, w in zip(vectors, norms, strict=True)])
    dist = np.nan_to_num(np.clip(pdist(x, "cosine"), 0.0, 2.0), nan=1.0)
    groups = fcluster(linkage(dist, method="average"), t=SAME_SECTION_DISTANCE, criterion="distance")
    groups = np.where(norms == 0, -np.arange(1, n + 1), groups)  # sections without chords never match
    order: dict[int, int] = {}
    out = []
    for g in groups:
        idx = order.setdefault(int(g), len(order))
        out.append(chr(ord("A") + idx) if idx < 26 else f"Z{idx - 25}")
    return out


def segment(cqt: np.ndarray, chords: list[dict], duration: float) -> list[dict]:
    """cqt: (frames, 288) magnitude at 22050/512 frames per second; chords from the chord model."""
    import scipy.signal

    if duration <= 0:
        return []
    if cqt.shape[0] < FPS * 2 * MIN_SECTION_S:
        return [{"start": 0.0, "end": round(duration, 3), "label": "A"}]
    size = max(int(round(BLOCK_S * FPS)), -(-cqt.shape[0] // MAX_BLOCKS))
    block_s = size / FPS
    curve = novelty(_features(cqt, size), max(2, int(round(KERNEL_HALF_S / block_s))))
    peaks, _ = scipy.signal.find_peaks(curve, distance=max(1, int(MIN_SECTION_S / block_s)), prominence=PEAK_PROMINENCE)
    changes = np.array(sorted({c["start"] for c in chords if c["start"] > 0}))
    bounds: list[float] = []
    for p in peaks:
        # the stacked chroma looks back STACK_STEPS blocks: its change shows up half of that late
        t = (p + 0.5 - (STACK_STEPS - 1) / 2) * block_s
        near = [float(s) for s in changes if abs(s - t) <= SNAP_S]
        if near:
            # Chords that share notes (C/F -> Am) blur the audio change: among the nearby chord
            # changes take the one whose chords before and after differ most; ties: the nearest.
            t = max(near, key=lambda s: (_contrast(chords, s), -abs(s - t)))
        if MIN_SECTION_S / 2 <= t <= duration - MIN_SECTION_S / 2 and (not bounds or t - bounds[-1] >= MIN_SECTION_S / 2):
            bounds.append(t)
    edges = [0.0, *bounds, duration]
    spans = list(zip(edges[:-1], edges[1:], strict=True))
    letters = _letters([_chord_vector(chords, a, b) for a, b in spans])
    return [{"start": round(a, 3), "end": round(b, 3), "label": lab} for (a, b), lab in zip(spans, letters, strict=True)]
