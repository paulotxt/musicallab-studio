"""Native Signalsmith Stretch for the offline export (ADR-022).

`mlab_stretch.dll` is built by infrastructure/scripts/build_stretch.py from the same Signalsmith
commit as the playback worklet (npm signalsmith-stretch 1.3.2) and renders exactly the worklet's
per-block loop (see engines/ai-engine/native/mlab_stretch.cpp), so an export at 0.75x or +2 st
is what the user heard. Lookup: the packaged runtime's `stretch/` folder (next to `python/`), then
the dev build in engines/ai-engine/vendor/stretch. Nothing else is loaded: no PATH, no env var.
"""

from __future__ import annotations

import ctypes
import os
import sys
import threading
from pathlib import Path

import numpy as np

DLL_NAME = "mlab_stretch.dll"
API_VERSION = 1
BLOCK = 128  # Web Audio render quantum: the worklet renders 128 frames per process() call

_ENGINE_ROOT = Path(__file__).resolve().parents[2]
_lock = threading.Lock()
_lib: ctypes.CDLL | None = None

_F32P = ctypes.POINTER(ctypes.c_float)
_I64 = ctypes.c_int64


class StretchUnavailable(RuntimeError):
    """The native stretch library is missing or does not match this engine."""


def dll_candidates() -> list[Path]:
    candidates = []
    if os.environ.get("MLAB_ENGINE_PACKAGED") == "1":
        candidates.append(Path(sys.executable).resolve().parent.parent / "stretch" / DLL_NAME)
    candidates.append(_ENGINE_ROOT / "vendor" / "stretch" / DLL_NAME)
    return candidates


def _load() -> ctypes.CDLL:
    global _lib
    with _lock:
        if _lib is not None:
            return _lib
        path = next((p for p in dll_candidates() if p.is_file()), None)
        if path is None:
            raise StretchUnavailable(
                "Processador de velocidade/tom para exportação não encontrado "
                "(rode infrastructure/scripts/build_stretch.py)"
            )
        lib = ctypes.CDLL(str(path), winmode=0)
        lib.mlab_stretch_version.restype = ctypes.c_int
        if lib.mlab_stretch_version() != API_VERSION:
            raise StretchUnavailable(f"{DLL_NAME} incompatível com este motor")
        lib.mlab_stretch_new.restype = ctypes.c_void_p
        lib.mlab_stretch_new.argtypes = [ctypes.c_int, ctypes.c_double]
        lib.mlab_stretch_free.argtypes = [ctypes.c_void_p]
        for name in ("mlab_stretch_input_latency", "mlab_stretch_output_latency"):
            getattr(lib, name).argtypes = [ctypes.c_void_p]
            getattr(lib, name).restype = ctypes.c_int
        lib.mlab_stretch_input_range.argtypes = [
            ctypes.c_void_p, ctypes.c_double, ctypes.c_double, _I64, ctypes.c_int,
            ctypes.POINTER(_I64), ctypes.POINTER(_I64),
        ]
        lib.mlab_stretch_render.restype = ctypes.c_int
        lib.mlab_stretch_render.argtypes = [
            ctypes.c_void_p, _F32P, _I64, _I64, _I64, ctypes.c_double, ctypes.c_double,
            ctypes.c_float, _I64, ctypes.c_int, _F32P,
        ]
        _lib = lib
        return lib


def available() -> bool:
    try:
        _load()
    except (StretchUnavailable, OSError):
        return False
    return True


class Stretch:
    """One Signalsmith instance configured like the playback node (presetDefault, `channels`)."""

    def __init__(self, channels: int, sample_rate: int) -> None:
        self._lib = _load()
        self.channels = channels
        self.sample_rate = sample_rate
        self._handle = self._lib.mlab_stretch_new(channels, float(sample_rate))
        if not self._handle:
            raise ValueError("invalid stretch configuration")

    def __enter__(self) -> Stretch:
        return self

    def __exit__(self, *_exc: object) -> None:
        self.close()

    def close(self) -> None:
        if self._handle:
            self._lib.mlab_stretch_free(self._handle)
            self._handle = None

    @property
    def latency_frames(self) -> tuple[int, int]:
        return (self._lib.mlab_stretch_input_latency(self._handle),
                self._lib.mlab_stretch_output_latency(self._handle))

    def input_range(self, start_s: float, rate: float, first_block: int, blocks: int) -> tuple[int, int]:
        """Song frames [first, last) that output blocks [first_block, first_block + blocks) read."""
        first, last = _I64(), _I64()
        self._lib.mlab_stretch_input_range(self._handle, start_s, rate, first_block, blocks,
                                           ctypes.byref(first), ctypes.byref(last))
        return first.value, last.value

    def render(self, window: np.ndarray, window_start: int, song_frames: int, start_s: float,
               rate: float, semitones: float, first_block: int, blocks: int) -> np.ndarray:
        """Output blocks as planar float32 (channels, blocks * 128). `window` is planar
        (channels, frames) float32 holding song frames from `window_start`."""
        if window.dtype != np.float32 or window.ndim != 2 or window.shape[0] != self.channels:
            raise ValueError("window must be float32 (channels, frames)")
        window = np.ascontiguousarray(window)
        out = np.empty((self.channels, blocks * BLOCK), np.float32)
        rc = self._lib.mlab_stretch_render(
            self._handle, window.ctypes.data_as(_F32P), window_start, window.shape[1], song_frames,
            start_s, rate, semitones, first_block, blocks, out.ctypes.data_as(_F32P),
        )
        if rc != 0:
            raise ValueError("input window does not cover the requested blocks")
        return out
