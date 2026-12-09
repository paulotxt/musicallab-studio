// Drawing of the beat strip under the main waveform (Phase 05): one tick per beat, taller numbered
// ticks on downbeats, on the same time axis as the waveform (waveView).

import { lowerBound } from "../../audio/metronome";
import { timeAtX, xAtTime } from "../studio/laneDraw";
import type { WaveViewState } from "../studio/waveView";

export interface BeatTick {
  x: number;
  time: number;
  /** Bar number (1-based) on a downbeat, null on other beats. */
  bar: number | null;
}

/** Beats visible in a view `width` CSS pixels wide, with bar numbers counted from the song start. */
export function visibleTicks(view: WaveViewState, width: number, beats: number[], downbeats: number[]): BeatTick[] {
  const t0 = timeAtX(view, 0);
  const t1 = timeAtX(view, width);
  const out: BeatTick[] = [];
  let bar = lowerBound(downbeats, t0 - 1e-4);
  for (let i = lowerBound(beats, t0); i < beats.length && beats[i]! <= t1; i++) {
    const time = beats[i]!;
    const isDown = bar < downbeats.length && Math.abs(downbeats[bar]! - time) < 1e-4;
    out.push({ x: xAtTime(view, time), time, bar: isDown ? bar + 1 : null });
    if (isDown) bar++;
  }
  return out;
}

/** The beat nearest `time` if it is within `tolerance` seconds, else `time` itself. */
export function snapToBeat(beats: number[], time: number, tolerance: number): number {
  const i = lowerBound(beats, time);
  let best = time;
  let distance = tolerance;
  for (const j of [i - 1, i]) {
    const beat = beats[j];
    if (beat !== undefined && Math.abs(beat - time) <= distance) {
      best = beat;
      distance = Math.abs(beat - time);
    }
  }
  return best;
}

export interface BeatScene {
  view: WaveViewState;
  beats: number[];
  downbeats: number[];
  position: number;
  /** Beats closer than this many CSS pixels are thinned (only downbeats drawn). */
  minSpacing: number;
}

export function drawBeats(g: CanvasRenderingContext2D, width: number, height: number, ratio: number, s: BeatScene): void {
  g.clearRect(0, 0, width, height);
  const ticks = visibleTicks(s.view, width / ratio, s.beats, s.downbeats);
  const spacing = ticks.length > 1 ? (ticks.at(-1)!.x - ticks[0]!.x) / (ticks.length - 1) : Infinity;
  const showBeats = spacing >= s.minSpacing;
  // Bar numbers every Nth bar so labels never overlap (~28 px each).
  const bars = ticks.filter((t) => t.bar !== null);
  const barSpacing = bars.length > 1 ? (bars.at(-1)!.x - bars[0]!.x) / (bars.length - 1) : Infinity;
  const labelEvery = Math.max(1, Math.ceil(28 / Math.max(barSpacing, 1)));
  g.font = `${10 * ratio}px ui-monospace, monospace`;
  g.textBaseline = "top";
  for (const tick of ticks) {
    const x = Math.round(tick.x * ratio);
    if (tick.bar !== null) {
      g.fillStyle = "rgba(124, 108, 242, 0.95)";
      g.fillRect(x, 0, ratio, height);
      if ((tick.bar - 1) % labelEvery === 0) {
        g.fillStyle = "rgba(244, 244, 245, 0.85)";
        g.fillText(String(tick.bar), x + 3 * ratio, 1 * ratio);
      }
    } else if (showBeats) {
      g.fillStyle = "rgba(150, 154, 165, 0.7)";
      g.fillRect(x, height * 0.55, ratio, height * 0.45);
    }
  }
  const playX = xAtTime(s.view, s.position) * ratio;
  if (playX >= 0 && playX <= width) {
    g.fillStyle = "rgba(244, 244, 245, 0.9)";
    g.fillRect(playX, 0, ratio, height);
  }
}
