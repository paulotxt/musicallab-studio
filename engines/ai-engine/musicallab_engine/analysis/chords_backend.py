"""Chord recognition with the lv-chordia ensemble (Phase 06, ADR-020). torch/librosa load lazily.

Pipeline, identical to lv-chordia's `chord_recognition` (checked against its golden output):
mono 22 050 Hz (decoded by FFmpeg here; librosa.load upstream) -> `librosa.hybrid_cqt`
(F#0, 36 bins per octave, 288 bins, hop 512) -> five ChordNet members, probabilities averaged ->
Viterbi over the "submission" vocabulary (~170 chords incl. 7ths, 9ths, inversions).

Weights: five state dicts pinned in the manifest (size + SHA-256), read with
`torch.load(weights_only=True)` and loaded with strict=True.
"""

from __future__ import annotations

import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any

import numpy as np

from musicallab_engine.ai_models import catalog
from musicallab_engine.separation.demucs_backend import GpuOutOfMemory

SAMPLE_RATE = 22050
HOP = 512
CQT_FMIN_NOTE = "F#0"
CHORD_LIST = Path(__file__).with_name("lv_chordia") / "submission_chord_list.txt"
CODE_VERSION = "1"


def params() -> dict[str, object]:
    return {"sample_rate": SAMPLE_RATE, "hop": HOP, "vocabulary": "submission", "decoder": "xhmm",
            "structure": "laplacian-1", "key": "kk-chords-1", "code": CODE_VERSION}


_cache_lock = threading.Lock()
_cached: tuple[str, list[Any]] | None = None


def load(models_dir: Path, spec: catalog.ModelSpec) -> list[Any]:
    global _cached
    with _cache_lock:
        if _cached is not None and _cached[0] == spec.combined_sha256:
            return _cached[1]
        _cached = None
    paths = catalog.verify_files(models_dir, spec)
    import torch

    from musicallab_engine.analysis.lv_chordia.chordnet import ChordNet

    nets = []
    for path in paths:
        state = torch.load(path, map_location="cpu", weights_only=True)
        net = ChordNet()
        try:
            net.load_state_dict(state["net"], strict=True)
        except (KeyError, RuntimeError, TypeError) as exc:
            raise catalog.ModelIntegrityError(f"Pesos de acordes inválidos ({path.name}): {exc}") from None
        nets.append(net.eval())
    with _cache_lock:
        _cached = (spec.combined_sha256, nets)
    return nets


def cqt(mono: np.ndarray) -> np.ndarray:
    """(frames, 288) float32 magnitude, as lv-chordia's CQTV2 extractor."""
    import librosa

    c = librosa.hybrid_cqt(mono, sr=SAMPLE_RATE, bins_per_octave=36, fmin=librosa.note_to_hz(CQT_FMIN_NOTE),
                           n_bins=288, tuning=None, hop_length=HOP)
    return np.abs(c).T.astype(np.float32)


def _is_cudnn_refusal(exc: BaseException) -> bool:
    return "CUDNN_STATUS_NOT_SUPPORTED" in str(exc)


def infer(nets: list[Any], features: np.ndarray, device: str, on_net: Callable[[int, int], None],
          check_cancelled: Callable[[], None]) -> tuple[list[np.ndarray], str]:
    """Averaged probabilities of the six heads, and where the LSTM ran ("device" or "cpu")."""
    import torch

    lstm_on_cpu = False
    sums: list[np.ndarray] | None = None
    try:
        x = torch.from_numpy(features).to(device)
        for i, net in enumerate(nets):
            check_cancelled()
            net.to(device)
            try:
                heads = net.infer(x, lstm_on_cpu=lstm_on_cpu)
            except RuntimeError as exc:
                if not device.startswith("cuda") or not _is_cudnn_refusal(exc):
                    raise
                lstm_on_cpu = True  # very long song: cuDNN refuses the sequence length
                heads = net.infer(x, lstm_on_cpu=True)
            probs = [h.float().cpu().numpy() for h in heads]
            sums = probs if sums is None else [a + b for a, b in zip(sums, probs, strict=True)]
            net.to("cpu")
            on_net(i + 1, len(nets))
    except torch.OutOfMemoryError as exc:
        raise GpuOutOfMemory(str(exc)) from None
    finally:
        for net in nets:
            net.to("cpu")
        if device.startswith("cuda"):
            torch.cuda.empty_cache()
    assert sums is not None
    return [s / len(nets) for s in sums], ("cpu" if lstm_on_cpu else device)


def decode(probs: list[np.ndarray], duration: float) -> list[dict]:
    """Chord segments {start, end, label, confidence}. confidence = mean, over the segment's frames,
    of the posterior of the chosen label among all labels of the vocabulary (0-1)."""
    from musicallab_engine.analysis.lv_chordia.xhmm import XHMMDecoder

    names, ids, logprob = XHMMDecoder(CHORD_LIST).decode_frames(probs)
    peak = logprob.max(axis=1, keepdims=True)
    norm = peak[:, 0] + np.log(np.exp(logprob - peak).sum(axis=1))
    posterior = np.exp(logprob[np.arange(len(ids)), ids] - norm)
    dt = HOP / SAMPLE_RATE
    out: list[dict] = []
    start = 0
    for i in range(len(ids)):
        if i + 1 == len(ids) or ids[i + 1] != ids[i]:
            end_s = duration if i + 1 == len(ids) else (i + 1) * dt
            out.append({"start": round(start * dt, 3), "end": round(min(end_s, duration), 3),
                        "label": names[ids[i]], "confidence": round(float(posterior[start:i + 1].mean()), 4)})
            start = i + 1
    return [c for c in out if c["end"] > c["start"]]
