// Metronome and count-in (Phase 05, ADR-018). Clicks are AudioBufferSourceNodes started at exact
// audio-clock times computed from the transport anchor (position = anchor + (clock − anchorClock)
// × rate), so they follow speed changes, loops and seeks. A timer only wakes the scheduler: it
// plans LOOKAHEAD_SECONDS ahead, more than the 1 s a hidden window's timers can be throttled to,
// and every change of the anchor cancels the clicks not yet heard and plans again.
// Clicks go to the master (volume/mute apply), not through the stretch node (pitch never shifts).

import type { AudioEngine } from "./AudioEngine";
import { positionAt, type TransportState } from "./transport";

export const LOOKAHEAD_SECONDS = 1.5;
const WAKE_MS = 100;
const CLICK_SECONDS = 0.03;
const HISTORY = 400;

export interface BeatGrid {
  beats: number[];
  downbeats: number[];
  beatsPerBar: number;
}

export interface Click {
  /** Audio-clock time. */
  clock: number;
  /** Song time of the beat, or null for a count-in click. */
  song: number | null;
  accent: boolean;
}

/** First index i with sorted[i] >= value. */
export function lowerBound(sorted: number[], value: number): number {
  let lo = 0;
  let hi = sorted.length;
  while (lo < hi) {
    const mid = (lo + hi) >> 1;
    if (sorted[mid]! < value) lo = mid + 1;
    else hi = mid;
  }
  return lo;
}

function isDownbeat(downbeats: number[], beat: number): boolean {
  const i = lowerBound(downbeats, beat - 1e-4);
  return i < downbeats.length && Math.abs(downbeats[i]! - beat) < 1e-4;
}

/**
 * Clicks of the beats heard in the clock interval [c0, c1) for a playing transport: before
 * `anchorClock` at `leadRate` (0 = nothing plays yet), after it at `rate`, wrapping at the loop end.
 */
export function clicksBetween(t: TransportState, grid: BeatGrid, c0: number, c1: number): Click[] {
  const out: Click[] = [];
  if (!t.playing || c1 <= c0 || grid.beats.length === 0) return out;
  const push = (clock: number, song: number) => out.push({ clock, song, accent: isDownbeat(grid.downbeats, song) });
  // Before the anchor: the previous speed (a change scheduled ahead), no loop handling needed.
  if (c0 < t.anchorClock) {
    const end = Math.min(c1, t.anchorClock);
    if (t.leadRate > 0) {
      const s0 = positionAt(t, c0);
      const s1 = positionAt(t, end);
      for (let i = lowerBound(grid.beats, s0); i < grid.beats.length && grid.beats[i]! < s1; i++) {
        push(t.anchorClock - (t.anchorPosition - grid.beats[i]!) / t.leadRate, grid.beats[i]!);
      }
    }
    c0 = end;
    if (c0 >= c1) return out;
  }
  const { loop } = t;
  let clock = c0;
  let song = positionAt(t, c0);
  for (let wraps = 0; wraps < 10_000; wraps++) {
    const looping = loop !== null && t.anchorPosition < loop.end && song < loop.end;
    const end = looping ? loop.end : t.duration;
    for (let i = lowerBound(grid.beats, song); i < grid.beats.length; i++) {
      const beat = grid.beats[i]!;
      if (beat >= end) break;
      const at = clock + (beat - song) / t.rate;
      if (at >= c1) return out;
      push(at, beat);
    }
    if (!looping) break;
    clock += (loop.end - song) / t.rate;
    if (clock >= c1) break;
    song = loop.start;
  }
  return out;
}

/** Count-in clicks before the song: `bars` bars of the grid's meter at its tempo × speed. */
export function countInPlan(
  grid: BeatGrid,
  from: number,
  rate: number,
  bars: number,
  t0: number,
): { clicks: Click[]; startClock: number } | null {
  const i = lowerBound(grid.beats, from - 0.02);
  const beat = grid.beats[i];
  if (beat === undefined || bars <= 0) return null;
  // Local beat length around the start (songs drift): median of the next intervals.
  const intervals: number[] = [];
  for (let k = Math.max(1, i); k < Math.min(grid.beats.length, i + 9); k++) intervals.push(grid.beats[k]! - grid.beats[k - 1]!);
  if (intervals.length === 0) return null;
  intervals.sort((a, b) => a - b);
  const period = intervals[intervals.length >> 1]! / rate;
  const count = bars * grid.beatsPerBar;
  const clicks: Click[] = [];
  for (let k = 0; k < count; k++) clicks.push({ clock: t0 + k * period, song: null, accent: k % grid.beatsPerBar === 0 });
  // The first song beat lands one beat after the last count-in click.
  const startClock = t0 + count * period - (Math.max(beat, from) - from) / rate;
  return { clicks, startClock };
}

function clickBuffer(ctx: BaseAudioContext, hz: number): AudioBuffer {
  const length = Math.round(CLICK_SECONDS * ctx.sampleRate);
  const buffer = ctx.createBuffer(1, length, ctx.sampleRate);
  const data = buffer.getChannelData(0);
  for (let i = 0; i < length; i++) data[i] = Math.exp(-i / (0.004 * ctx.sampleRate)) * Math.sin((2 * Math.PI * hz * i) / ctx.sampleRate);
  return buffer;
}

export class Metronome {
  private grid: BeatGrid | null = null;
  private _enabled = false;
  private _volume = 0.7;
  private output: { ctx: AudioContext; gain: GainNode; accent: AudioBuffer; normal: AudioBuffer } | null = null;
  private pending: { source: AudioBufferSourceNode; clock: number }[] = [];
  private plannedUntil = 0;
  private lastClock = -Infinity;
  private timer: ReturnType<typeof setInterval> | null = null;
  /** Clicks scheduled (most recent last), for in-app verification. */
  readonly history: Click[] = [];

  constructor(private readonly engine: AudioEngine) {
    engine.on("anchor", () => this.replan());
    engine.on("pause", () => this.replan());
    engine.on("ended", () => this.replan());
    engine.on("load", () => this.replan());
  }

  get enabled(): boolean {
    return this._enabled;
  }
  get volume(): number {
    return this._volume;
  }

  setGrid(grid: BeatGrid | null): void {
    this.grid = grid && grid.beats.length > 0 ? grid : null;
    this.replan();
  }

  setEnabled(enabled: boolean): void {
    this._enabled = enabled;
    this.replan();
  }

  setVolume(volume: number): void {
    this._volume = Math.min(Math.max(volume, 0), 1);
    if (this.output) this.output.gain.gain.setTargetAtTime(this._volume, this.output.ctx.currentTime, 0.01);
  }

  /**
   * Starts playback, after `bars` bars of count-in clicks when there is a beat grid. The song's
   * first beat at or after the start position lands exactly one beat after the last click.
   */
  async play(bars: number): Promise<void> {
    const engine = this.engine;
    if (engine.playing) return;
    if (bars <= 0 || !this.grid) return engine.play();
    await engine.prepare();
    const out = this.out();
    const t0 = out.ctx.currentTime + Math.max(0.1, engine.startLatency);
    const plan = countInPlan(this.grid, engine.startPosition, engine.rate, bars, t0);
    if (!plan) return engine.play();
    await engine.play({ at: plan.startClock });
    // After play(): its "anchor" replan must not cancel these.
    for (const click of plan.clicks) this.schedule(click);
  }

  private out() {
    if (!this.output || this.output.ctx !== this.engine.auxiliaryOutput().ctx) {
      const { ctx, destination } = this.engine.auxiliaryOutput();
      const gain = ctx.createGain();
      gain.gain.value = this._volume;
      gain.connect(destination);
      this.output = { ctx, gain, accent: clickBuffer(ctx, 1600), normal: clickBuffer(ctx, 1000) };
    }
    return this.output;
  }

  private schedule(click: Click): void {
    const out = this.out();
    if (click.clock < out.ctx.currentTime) return;
    const source = out.ctx.createBufferSource();
    source.buffer = click.accent ? out.accent : out.normal;
    source.connect(out.gain);
    source.start(click.clock);
    const entry = { source, clock: click.clock };
    this.pending.push(entry);
    source.onended = () => {
      source.disconnect();
      this.pending = this.pending.filter((p) => p !== entry);
    };
    this.history.push(click);
    if (this.history.length > HISTORY) this.history.splice(0, this.history.length - HISTORY);
  }

  /** Cancels clicks not yet heard and plans again from now (or stops when nothing should click). */
  private replan(): void {
    const now = this.output?.ctx.currentTime ?? 0;
    for (const p of this.pending.splice(0)) {
      if (p.clock <= now) continue; // already sounding
      p.source.onended = null;
      try {
        p.source.stop();
      } catch {
        // not started
      }
      p.source.disconnect();
    }
    this.history.splice(0, this.history.length, ...this.history.filter((c) => c.clock <= now));
    this.plannedUntil = now;
    this.lastClock = now;
    const active = this._enabled && this.grid !== null && this.engine.playing && this.engine.stretchInfo.path !== null;
    if (!active) {
      if (this.timer !== null) clearInterval(this.timer);
      this.timer = null;
      return;
    }
    this.tick();
    this.timer ??= setInterval(() => this.tick(), WAKE_MS);
  }

  private tick(): void {
    if (!this.grid || !this._enabled || !this.engine.playing) return;
    const out = this.out();
    const now = out.ctx.currentTime;
    const from = Math.max(this.plannedUntil, now);
    const until = now + LOOKAHEAD_SECONDS;
    for (const click of clicksBetween(this.engine.transport, this.grid, from, until)) {
      if (click.clock <= this.lastClock + 1e-4) continue; // boundary between two plans
      this.schedule(click);
      this.lastClock = click.clock;
    }
    this.plannedUntil = until;
  }
}
