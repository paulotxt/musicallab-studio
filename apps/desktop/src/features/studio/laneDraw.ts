// Drawing of one stem lane: the stem's peaks over the same time window as the main waveform.
// Pure helpers are exported for tests; `drawLane` paints a 2D canvas context.

import type { LoopRegion } from "../../audio/transport";
import type { WaveViewState } from "./waveView";

/** Time (s) under a horizontal pixel of the view. */
export function timeAtX(view: WaveViewState, x: number): number {
  return (view.scrollPx + x) / view.pxPerSec;
}

/** Horizontal pixel (may be outside the canvas) of a time. */
export function xAtTime(view: WaveViewState, time: number): number {
  return time * view.pxPerSec - view.scrollPx;
}

/**
 * Lowest and highest value of the [min, max] peak pairs covering [t0, t1) at `rate` pairs per
 * second; at least one pair is read, so zooming past the peak resolution still draws.
 */
export function columnPeak(peaks: ArrayLike<number>, rate: number, t0: number, t1: number): [number, number] {
  const pairs = Math.floor(peaks.length / 2);
  if (pairs === 0 || t1 <= 0) return [0, 0];
  const from = Math.max(0, Math.floor(t0 * rate));
  if (from >= pairs) return [0, 0];
  const to = Math.min(pairs, Math.max(from + 1, Math.ceil(t1 * rate)));
  let lo = 0;
  let hi = 0;
  for (let i = from; i < to; i++) {
    lo = Math.min(lo, peaks[i * 2] ?? 0);
    hi = Math.max(hi, peaks[i * 2 + 1] ?? 0);
  }
  return [lo, hi];
}

export interface LaneScene {
  peaks: Float32Array;
  /** Peak pairs per second (pairs / song duration). */
  rate: number;
  duration: number;
  view: WaveViewState;
  position: number;
  color: string;
  /** Linear gain of the channel's fader, so the drawing follows the fader. */
  gain: number;
  audible: boolean;
  selection: LoopRegion | null;
  loopOn: boolean;
  markers: number[];
  /** Bar starts (beat grid), drawn as faint lines; empty without a grid. */
  downbeats: number[];
}

export function drawLane(g: CanvasRenderingContext2D, width: number, height: number, ratio: number, s: LaneScene): void {
  g.clearRect(0, 0, width, height);
  const mid = height / 2;
  const cssWidth = width / ratio;

  if (s.selection) {
    const a = xAtTime(s.view, s.selection.start) * ratio;
    const b = xAtTime(s.view, s.selection.end) * ratio;
    g.fillStyle = s.loopOn ? "rgba(124, 108, 242, 0.22)" : "rgba(124, 108, 242, 0.12)";
    g.fillRect(a, 0, b - a, height);
  }

  const playedX = Math.min(width, Math.max(0, xAtTime(s.view, s.position) * ratio));
  const scale = Math.min(s.gain, 2) * mid;
  for (let px = 0; px < width; px++) {
    const x = px / ratio;
    if (x >= cssWidth) break;
    const t0 = timeAtX(s.view, x);
    if (t0 >= s.duration) break;
    const [lo, hi] = columnPeak(s.peaks, s.rate, t0, timeAtX(s.view, x + 1 / ratio));
    g.globalAlpha = (s.audible ? 1 : 0.3) * (px < playedX ? 1 : 0.55);
    g.fillStyle = s.color;
    const top = mid - Math.min(hi * scale, mid);
    const bottom = mid - Math.max(lo * scale, -mid);
    g.fillRect(px, top, 1, Math.max(1, bottom - top));
  }
  g.globalAlpha = 1;

  g.fillStyle = "rgba(124, 108, 242, 0.25)";
  for (const time of s.downbeats) {
    const x = xAtTime(s.view, time) * ratio;
    if (x > width) break;
    if (x >= 0) g.fillRect(Math.round(x), 0, ratio, height);
  }

  g.fillStyle = "rgba(233, 162, 59, 0.9)";
  for (const time of s.markers) {
    const x = xAtTime(s.view, time) * ratio;
    if (x >= 0 && x <= width) g.fillRect(x, 0, ratio, height);
  }
  if (playedX > 0 && playedX < width) {
    g.fillStyle = "rgba(244, 244, 245, 0.9)";
    g.fillRect(playedX, 0, ratio, height);
  }
}
