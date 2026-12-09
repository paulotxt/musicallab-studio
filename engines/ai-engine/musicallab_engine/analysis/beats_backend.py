"""Beat This! inference (ADR-018). torch and beat_this are imported lazily.

The model, the log-mel front end and the "minimal" post-processor come from the `beat_this`
package (CPJKU, MIT). `beat_this.inference` is not imported: it pulls in `soxr` (resampling),
which we do with FFmpeg instead. `split_piece` / `aggregate_prediction` below are copied from
beat_this/inference.py (MIT License, Copyright (c) 2024 Institute of Computational Perception,
JKU Linz) and changed only to report progress and check for cancellation per chunk.

Loading: the Lightning checkpoint is read with `torch.load(weights_only=True)` after the full
SHA-256 check; the BeatThis state dict (prefix "model.") is loaded with strict=True.
"""

from __future__ import annotations

import inspect
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any

import numpy as np

from musicallab_engine.ai_models import catalog
from musicallab_engine.separation.demucs_backend import GpuOutOfMemory

SAMPLE_RATE = 22050
FPS = 50
CHUNK_FRAMES = 1500   # 30 s, the training length
BORDER_FRAMES = 6
CODE_VERSION = "1"


def params() -> dict[str, object]:
    return {"sample_rate": SAMPLE_RATE, "chunk": CHUNK_FRAMES, "border": BORDER_FRAMES,
            "postprocessor": "minimal", "code": CODE_VERSION}


_cache_lock = threading.Lock()
_cached: tuple[str, Any] | None = None


def load(models_dir: Path, spec: catalog.ModelSpec) -> Any:
    global _cached
    with _cache_lock:
        if _cached is not None and _cached[0] == spec.combined_sha256:
            return _cached[1]
        _cached = None
    [path] = catalog.verify_files(models_dir, spec)
    import torch
    from beat_this.model.beat_tracker import BeatThis

    checkpoint = torch.load(path, map_location="cpu", weights_only=True)
    try:
        allowed = set(inspect.signature(BeatThis).parameters)
        hparams = {k: v for k, v in checkpoint["hyper_parameters"].items() if k in allowed}
        state = {k[len("model."):]: v for k, v in checkpoint["state_dict"].items() if k.startswith("model.")}
        model = BeatThis(**hparams)
        model.load_state_dict(state, strict=True)
    except (KeyError, RuntimeError, TypeError) as exc:
        raise catalog.ModelIntegrityError(f"Checkpoint do Beat This! inválido: {exc}") from None
    model.eval()
    with _cache_lock:
        _cached = (spec.combined_sha256, model)
    return model


def split_piece(spect: Any, chunk_size: int, border_size: int) -> tuple[list[Any], list[int]]:
    import torch.nn.functional as F

    n = len(spect)
    starts = np.arange(-border_size, n - border_size, chunk_size - 2 * border_size)
    if n > chunk_size - 2 * border_size:
        starts[-1] = n - (chunk_size - border_size)
    chunks = []
    for start in starts:
        part = spect[max(int(start), 0): min(int(start) + chunk_size, n)]
        left = max(0, -int(start))
        right = max(0, min(border_size, int(start) + chunk_size - n))
        chunks.append(F.pad(part, (0, 0, left, right), "constant", 0) if left or right else part)
    return chunks, [int(s) for s in starts]


def aggregate(preds: list[dict[str, Any]], starts: list[int], full_size: int, chunk_size: int,
              border_size: int, device: Any) -> tuple[Any, Any]:
    """keep_first: earlier chunks win where they overlap."""
    import torch

    beat = torch.full((full_size,), -1000.0, device=device)
    downbeat = torch.full((full_size,), -1000.0, device=device)
    for start, pred in reversed(list(zip(starts, preds, strict=True))):
        b = pred["beat"][border_size:-border_size]
        d = pred["downbeat"][border_size:-border_size]
        lo, hi = start + border_size, start + chunk_size - border_size
        beat[lo:hi] = b[: max(0, min(hi, full_size) - lo)]
        downbeat[lo:hi] = d[: max(0, min(hi, full_size) - lo)]
    return beat, downbeat


def analyze(
    model: Any,
    mono: np.ndarray,
    device: str,
    on_chunk: Callable[[int, int], None],
    check_cancelled: Callable[[], None],
) -> tuple[np.ndarray, np.ndarray]:
    """mono: (samples,) float32 at 22 050 Hz. Returns (beats, downbeats) in seconds."""
    import torch
    from beat_this.model.postprocessor import Postprocessor
    from beat_this.preprocessing import LogMelSpect

    try:
        model.to(device)
        with torch.inference_mode():
            spect = LogMelSpect(device=device)(torch.from_numpy(np.ascontiguousarray(mono)).to(device))
            chunks, starts = split_piece(spect, CHUNK_FRAMES, BORDER_FRAMES)
            preds = []
            for i, chunk in enumerate(chunks):
                check_cancelled()
                out = model(chunk.unsqueeze(0))
                preds.append({"beat": out["beat"][0].float(), "downbeat": out["downbeat"][0].float()})
                on_chunk(i + 1, len(chunks))
            beat, downbeat = aggregate(preds, starts, spect.shape[0], CHUNK_FRAMES, BORDER_FRAMES, spect.device)
            beats, downbeats = Postprocessor(type="minimal", fps=FPS)(beat.cpu(), downbeat.cpu())
    except torch.OutOfMemoryError as exc:
        raise GpuOutOfMemory(str(exc)) from None
    finally:
        model.to("cpu")
        if device.startswith("cuda"):
            torch.cuda.empty_cache()
    return np.asarray(beats, dtype=np.float64), np.asarray(downbeats, dtype=np.float64)
