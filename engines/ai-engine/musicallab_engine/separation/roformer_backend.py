"""Mel-Band RoFormer vocal model (ADR-017). torch is imported lazily so the engine starts fast.

Loading: the checkpoint is a plain state dict (OrderedDict of tensors). It is loaded with
`torch.load(weights_only=True)` only after the full SHA-256 check against the manifest, then
`load_state_dict(strict=True)`: a missing, extra or differently shaped parameter is an error.

Inference follows ZFTurbo's `demix` for this model: 8 s chunks (352 800 samples), step of half a
chunk, a linear fade of chunk/10 at both ends of each window (none at the outer edges), the
signal reflect-padded by one border on each side and the border removed at the end. One chunk
per call: progress per chunk, cancellation between chunks. On CUDA it runs under float16
autocast, as the model was trained (`use_amp: true`).
"""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any

import numpy as np

from musicallab_engine.ai_models import catalog
from musicallab_engine.separation.demucs_backend import GpuOutOfMemory

logger = logging.getLogger(__name__)

SAMPLE_RATE = 44100
CHUNK_SIZE = 352_800
NUM_OVERLAP = 2
CODE_VERSION = "1"

# configs/KimberleyJensen/config_vocals_mel_band_roformer_kj.yaml (model section, inference keys)
KJ_VOCALS_CONFIG: dict[str, Any] = {
    "dim": 384, "depth": 6, "stereo": True, "num_stems": 1,
    "time_transformer_depth": 1, "freq_transformer_depth": 1, "num_bands": 60,
    "dim_head": 64, "heads": 8, "sample_rate": 44100, "stft_n_fft": 2048,
    "stft_hop_length": 441, "stft_win_length": 2048, "stft_normalized": False,
    "mask_estimator_depth": 2,
}


def params() -> dict[str, object]:
    return {"chunk_size": CHUNK_SIZE, "num_overlap": NUM_OVERLAP, "amp": "cuda-fp16", "code": CODE_VERSION}


def build(config: dict[str, Any] | None = None) -> Any:
    from musicallab_engine.separation.mel_band_roformer import MelBandRoformer

    cfg = dict(KJ_VOCALS_CONFIG if config is None else config)
    dim = cfg.pop("dim")
    return MelBandRoformer(dim, **cfg)


def _load_state(path: Path) -> dict[str, Any]:
    import torch

    state = torch.load(path, map_location="cpu", weights_only=True)
    if isinstance(state, dict) and "state_dict" in state and isinstance(state["state_dict"], dict):
        state = state["state_dict"]
    if not isinstance(state, dict):
        raise catalog.ModelIntegrityError("Checkpoint do RoFormer em formato inesperado")
    if state and all(k.startswith("model.") for k in state):
        state = {k[len("model."):]: v for k, v in state.items()}
    return state


_cache_lock = threading.Lock()
_cached: tuple[str, Any] | None = None


def load(models_dir: Path, spec: catalog.ModelSpec, model_file: catalog.ModelFile) -> Any:
    """Verified, cached Mel-Band RoFormer for the given manifest file."""
    global _cached
    with _cache_lock:
        if _cached is not None and _cached[0] == model_file.sha256:
            return _cached[1]
        _cached = None
    path = catalog.verify_file(models_dir, spec, model_file)
    model = build()
    try:
        model.load_state_dict(_load_state(path), strict=True)
    except RuntimeError as exc:
        raise catalog.ModelIntegrityError(f"Pesos do RoFormer não correspondem à arquitetura: {exc}") from None
    model.eval()
    with _cache_lock:
        _cached = (model_file.sha256, model)
    return model


def _window(size: int, fade: int) -> np.ndarray:
    window = np.ones(size, dtype=np.float32)
    window[:fade] = np.linspace(0, 1, fade, dtype=np.float32)
    window[-fade:] = np.linspace(1, 0, fade, dtype=np.float32)
    return window


def chunk_starts(length: int, chunk_size: int = CHUNK_SIZE, num_overlap: int = NUM_OVERLAP) -> list[int]:
    step = chunk_size // num_overlap
    return list(range(0, length, step))


def separate(
    model: Any,
    mix: np.ndarray,
    device: str,
    on_segment: Callable[[int, int], None],
    check_cancelled: Callable[[], None],
    chunk_size: int = CHUNK_SIZE,
    num_overlap: int = NUM_OVERLAP,
) -> np.ndarray:
    """mix: (2, samples) float32 at 44.1 kHz. Returns the vocals, (2, samples) float32."""
    import torch

    length_init = mix.shape[-1]
    fade = chunk_size // 10
    step = chunk_size // num_overlap
    border = chunk_size - step
    padded = length_init > 2 * border and border > 0
    wav = torch.from_numpy(np.ascontiguousarray(mix, dtype=np.float32))
    if padded:
        wav = torch.nn.functional.pad(wav[None], (border, border), mode="reflect")[0]
    length = wav.shape[-1]
    base = torch.from_numpy(_window(chunk_size, fade))
    result = torch.zeros_like(wav)
    counter = torch.zeros_like(wav)
    starts = chunk_starts(length, chunk_size, num_overlap)
    use_amp = device.startswith("cuda")
    try:
        model.to(device)
        with torch.inference_mode(), torch.autocast("cuda", dtype=torch.float16, enabled=use_amp):
            for index, start in enumerate(starts):
                check_cancelled()
                part = wav[:, start:start + chunk_size]
                seg_len = part.shape[-1]
                if seg_len < chunk_size:
                    mode = "reflect" if seg_len > chunk_size // 2 else "constant"
                    part = torch.nn.functional.pad(part[None], (0, chunk_size - seg_len), mode=mode)[0]
                out = model(part[None].to(device))[0].float().cpu()
                window = base.clone()
                if index == 0:
                    window[:fade] = 1.0
                if index == len(starts) - 1:
                    window[-fade:] = 1.0
                result[:, start:start + seg_len] += out[:, :seg_len] * window[:seg_len]
                counter[:, start:start + seg_len] += window[:seg_len]
                on_segment(index + 1, len(starts))
    except torch.OutOfMemoryError as exc:
        raise GpuOutOfMemory(str(exc)) from None
    finally:
        model.to("cpu")
        if device.startswith("cuda"):
            torch.cuda.empty_cache()
    estimate = (result / counter).numpy()
    np.nan_to_num(estimate, copy=False, nan=0.0)
    if padded:
        estimate = estimate[:, border:-border]
    return np.ascontiguousarray(estimate[:, :length_init], dtype=np.float32)
