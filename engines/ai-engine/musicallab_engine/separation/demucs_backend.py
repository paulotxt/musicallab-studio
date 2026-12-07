"""Demucs inference (ADR-013). torch/demucs are imported lazily so the engine starts fast.

Loading: `demucs.states.load_model(path)` calls `torch.load(path)` with the old unsafe default,
which torch >= 2.6 refuses. We load every file ourselves with `weights_only=True` and an explicit
allowlist of the few globals these checkpoints reference, after the full SHA-256 check against the
manifest. Arbitrary pickled code is never executed.

Inference: `demucs.apply.apply_model` with split=True does the overlap-add (triangular windows,
overlap 0.25) and calls `pool.submit(...)` once per segment, then `.result()` in order. We pass
our own pool whose `.result()` checks for cancellation and reports progress, so the numerical path
is exactly Demucs' own.
"""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable
from fractions import Fraction
from pathlib import Path
from typing import Any

import numpy as np

from musicallab_engine.ai_models import catalog

logger = logging.getLogger(__name__)

SAMPLE_RATE = 44100
SHIFTS = 1
OVERLAP = 0.25


def _safe_globals() -> list[Any]:
    import numpy
    from demucs.hdemucs import HDemucs
    from demucs.htdemucs import HTDemucs
    from numpy._core.multiarray import scalar

    dtype_classes = {type(numpy.dtype(t)) for t in (numpy.float64, numpy.float32, numpy.int64, numpy.int32)}
    return [
        HTDemucs, HDemucs, Fraction, numpy.dtype, *dtype_classes,
        scalar, (scalar, "numpy.core.multiarray.scalar"),  # numpy 2 / numpy 1 pickles
    ]


def _load_file(path: Path) -> Any:
    import torch
    from demucs import states

    with torch.serialization.safe_globals(_safe_globals()):
        package = torch.load(path, map_location="cpu", weights_only=True)
    model = states.load_model(package)
    model.eval()
    return model


_cache_lock = threading.Lock()
_cached: tuple[str, Any] | None = None


def load(models_dir: Path, spec: catalog.ModelSpec) -> Any:
    """Verified, cached (one model kept in RAM) Demucs model or bag of models."""
    global _cached
    with _cache_lock:
        if _cached is not None and _cached[0] == spec.combined_sha256:
            return _cached[1]
        _cached = None
    paths = catalog.verify_files(models_dir, spec)
    from demucs.apply import BagOfModels

    models = [_load_file(p) for p in paths]
    if len(models) == 1 and spec.weights is None:
        model = models[0]
    else:
        weights = [list(w) for w in spec.weights] if spec.weights is not None else None
        model = BagOfModels(models, weights)
    if list(model.sources) != list(spec.sources) or model.samplerate != SAMPLE_RATE:
        raise catalog.ModelIntegrityError(f"Modelo {spec.id} não corresponde ao manifesto")
    with _cache_lock:
        _cached = (spec.combined_sha256, model)
    return model


def passes(model: Any) -> int:
    from demucs.apply import BagOfModels

    count = len(model.models) if isinstance(model, BagOfModels) else 1
    return count * max(SHIFTS, 1)


class _ProgressPool:
    """Executor for apply_model: runs each segment lazily on `.result()`, in order."""

    def __init__(self, total_passes: int, on_segment: Callable[[int, int], None],
                 check_cancelled: Callable[[], None]) -> None:
        self._passes = total_passes
        self._on_segment = on_segment
        self._check = check_cancelled
        self._submitted = 0
        self._per_pass: int | None = None
        self.done = 0

    def submit(self, fn: Callable[..., Any], *args: Any, **kwargs: Any) -> Any:
        self._submitted += 1
        pool = self

        class _Deferred:
            def result(self) -> Any:
                return pool._run(fn, args, kwargs)

        return _Deferred()

    def _run(self, fn: Callable[..., Any], args: tuple[Any, ...], kwargs: dict[str, Any]) -> Any:
        if self._per_pass is None:
            self._per_pass = self._submitted  # all segments of a pass are submitted first
        self._check()
        out = fn(*args, **kwargs)
        self.done += 1
        total = max(self.done, self._passes * self._per_pass)
        self._on_segment(self.done, total)
        return out


class GpuOutOfMemory(RuntimeError):
    pass


def separate(
    model: Any,
    mix: np.ndarray,
    device: str,
    on_segment: Callable[[int, int], None],
    check_cancelled: Callable[[], None],
) -> np.ndarray:
    """mix: (2, samples) float32 at 44.1 kHz. Returns (sources, 2, samples) float32."""
    import torch
    from demucs.apply import apply_model

    wav = torch.from_numpy(np.ascontiguousarray(mix))
    ref = wav.mean(0)
    mean, std = float(ref.mean()), float(ref.std())
    if not np.isfinite(std) or std < 1e-8:
        std = 1.0  # digital silence: Demucs' normalization would divide by zero
    wav = (wav - mean) / std
    pool = _ProgressPool(passes(model), on_segment, check_cancelled)
    try:
        with torch.no_grad():
            out = apply_model(
                model, wav[None], shifts=SHIFTS, split=True, overlap=OVERLAP,
                device=device, pool=pool,
            )[0]
    except torch.OutOfMemoryError as exc:
        raise GpuOutOfMemory(str(exc)) from None
    finally:
        model.to("cpu")
        if device.startswith("cuda"):
            torch.cuda.empty_cache()
    out = out * std + mean
    return out.numpy().astype(np.float32, copy=False)


def best_device() -> str:
    import torch

    return "cuda" if torch.cuda.is_available() else "cpu"


def demucs_version() -> str:
    from importlib.metadata import PackageNotFoundError, version

    try:
        return version("demucs")
    except PackageNotFoundError:
        return "missing"
