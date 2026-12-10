"""Mixer math of the export, mirroring the playback graph (docs/AUDIO_ENGINE.md, "Mixer").

Per layer the app runs GainNode -> StereoPannerNode -> master. The gains and pans come from the
app as it plays (features/mixer/mix.ts layerGains/layerPans), so the export receives the same
numbers instead of recomputing mute/solo rules. Only the panner is reimplemented here: the Web
Audio StereoPannerNode algorithm for stereo input (a balance with an equal-power law), not a
plain linear pan.
"""

from __future__ import annotations

import math

import numpy as np


def stereo_panner(left: np.ndarray, right: np.ndarray, pan: float) -> tuple[np.ndarray, np.ndarray]:
    """Web Audio StereoPannerNode, stereo input (spec: "StereoPannerNode panning algorithm")."""
    pan = min(max(pan, -1.0), 1.0)
    if pan == 0.0:
        return left, right
    if pan < 0.0:
        x = pan + 1.0
        gain_l, gain_r = math.cos(x * math.pi / 2), math.sin(x * math.pi / 2)
        return (left + right * np.float32(gain_l)), right * np.float32(gain_r)
    x = pan
    gain_l, gain_r = math.cos(x * math.pi / 2), math.sin(x * math.pi / 2)
    return left * np.float32(gain_l), (right + left * np.float32(gain_r))


def mix(layers: np.ndarray, gains: list[float], pans: list[float]) -> np.ndarray:
    """Sum of the layers after gain and pan, in layer order (float32, like the graph).

    `layers` is planar (2 * n, frames): [L0, R0, L1, R1, ...]. Returns (2, frames)."""
    frames = layers.shape[1]
    out = np.zeros((2, frames), np.float32)
    for index, (gain, pan) in enumerate(zip(gains, pans, strict=True)):
        if gain == 0.0:
            continue
        left = layers[2 * index] * np.float32(gain) if gain != 1.0 else layers[2 * index]
        right = layers[2 * index + 1] * np.float32(gain) if gain != 1.0 else layers[2 * index + 1]
        left, right = stereo_panner(left, right, pan)
        out[0] += left
        out[1] += right
    return out


class PeakMeter:
    """Running peak and count of samples beyond full scale (they clip in integer formats)."""

    def __init__(self) -> None:
        self.peak = 0.0
        self.clipped = 0

    def add(self, block: np.ndarray) -> None:
        if block.size:
            magnitude = np.abs(block)
            self.peak = max(self.peak, float(magnitude.max()))
            self.clipped += int(np.count_nonzero(magnitude > 1.0))

    @property
    def peak_dbfs(self) -> float | None:
        return round(20 * math.log10(self.peak), 2) if self.peak > 0 else None
