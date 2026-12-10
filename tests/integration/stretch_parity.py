"""Export vs playback stretch parity (ADR-022): the engine's native Signalsmith (mlab_stretch.dll,
through musicallab_engine.audio.stretch) against the playback WASM (node_modules
signalsmith-stretch 1.3.2, run in Node with the worklet's per-block loop), same 14-channel
layout as the app, on a music-like test signal in 3 layers.

Reports the waveform SNR (identical algorithm and float behaviour -> high) and the SNR of the
STFT magnitudes (phase-insensitive: what the ear compares). With a pitch shift the phase of the
two builds drifts slowly apart (sin/cos of different math libraries), the magnitudes do not.

Usage (repo root): engines\\ai-engine\\.venv\\Scripts\\python.exe tests\\integration\\stretch_parity.py
"""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "engines" / "ai-engine"))
from musicallab_engine.audio import stretch as native  # noqa: E402

MJS = ROOT / "node_modules" / "signalsmith-stretch" / "SignalsmithStretch.mjs"
RUNNER = Path(__file__).with_name("stretch_parity_wasm.mjs")
SR, C, LAYERS = 48000, 14, 3
CASES = [(0.75, 0, 80.0), (0.5, 0, 80.0), (1.25, -2, 40.0), (1.0, 3, 40.0), (1.5, -12, 30.0), (0.55, 12, 20.0)]
MAG_MIN = 30.0  # dB, every case


def signal() -> np.ndarray:
    rng = np.random.default_rng(1)
    t = np.arange(SR * 12) / SR
    sig = np.zeros((C, t.size), np.float32)
    beats = np.zeros_like(t)
    for b in np.arange(0, 12, 0.5):
        idx = (t >= b) & (t < b + 0.15)
        beats[idx] += np.exp(-(t[idx] - b) * 30)
    for ch in range(2 * LAYERS):
        f0 = [220, 277.18, 329.63, 196, 110, 164.8][ch]
        tone = sum(np.sin(2 * np.pi * f0 * h * t) / h for h in range(1, 8)) * 0.12
        sig[ch] = tone * (0.6 + 0.4 * np.sin(2 * np.pi * 0.3 * t)) + rng.standard_normal(t.size) * beats * 0.25
    return sig


def native_render(sig: np.ndarray, rate: float, semitones: int) -> np.ndarray:
    frames = sig.shape[1]
    total = int(np.floor(frames / rate + 0.5))
    blocks = -(-total // native.BLOCK)
    with native.Stretch(C, SR) as st:
        first, last = st.input_range(0.0, rate, 0, blocks)
        window = np.zeros((C, last - first), np.float32)
        a, b = max(first, 0), min(last, frames)
        window[:, a - first:b - first] = sig[:, a:b]
        return st.render(window, first, frames, 0.0, rate, semitones, 0, blocks)[:, :total]


def magnitudes(x: np.ndarray, n: int = 2048, hop: int = 512) -> np.ndarray:
    w = np.hanning(n).astype(np.float32)
    frames = np.stack([x[:, s:s + n] * w for s in range(0, x.shape[1] - n, hop)], 1)
    return np.abs(np.fft.rfft(frames, axis=-1))


def main() -> int:
    sig = signal()
    failures = 0
    with tempfile.TemporaryDirectory() as tmp:
        src, dst = Path(tmp) / "in.f32", Path(tmp) / "out.f32"
        src.write_bytes(sig.tobytes())
        for rate, semitones, wave_min in CASES:
            run = subprocess.run(["node", str(RUNNER), str(MJS), str(src), str(dst), str(C), str(SR), str(rate), str(semitones)],
                                 capture_output=True, text=True, check=True)
            meta = json.loads(run.stdout)
            wasm = np.frombuffer(dst.read_bytes(), np.float32).reshape(C, -1)[: 2 * LAYERS]
            ours = native_render(sig, rate, semitones)[: 2 * LAYERS]
            m = min(wasm.shape[1], ours.shape[1])
            wasm, ours = wasm[:, :m], ours[:, :m]
            wave = 10 * np.log10((wasm ** 2).sum() / max(((ours - wasm) ** 2).sum(), 1e-30))
            W, N = magnitudes(wasm), magnitudes(ours)
            mag = 10 * np.log10((W ** 2).sum() / max(((W - N) ** 2).sum(), 1e-30))
            ok = mag >= MAG_MIN and wave >= wave_min
            failures += not ok
            print(f"{'ok  ' if ok else 'FAIL'} {rate:.2f}x {semitones:+3d} st  latency {meta['inLat']}+{meta['outLat']}  "
                  f"waveform SNR {wave:6.1f} dB (min {wave_min:.0f})  magnitude SNR {mag:6.1f} dB (min {MAG_MIN:.0f})")
    print("parity:", "ok" if not failures else f"{failures} case(s) failed")
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
