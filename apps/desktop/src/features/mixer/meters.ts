// Level meters (Phase 04). One requestAnimationFrame loop reads the AudioEngine's analysers and
// paints registered canvases directly: meter values never go through React or Zustand, so the
// mixer does not re-render at 60 Hz. Display only; no audio timing depends on this loop (ADR-011).

import { audioEngine } from "../../audio/engineInstance";

/** dBFS shown at the bottom and top of a meter. */
export const METER_FLOOR_DB = -60;
export const METER_CEIL_DB = 6;
/** Above this linear peak the signal is clipping at the output (0 dBFS). */
export const CLIP_LEVEL = 1;
/** How fast a displayed peak falls (dB per second). */
const FALL_DB_PER_S = 24;

export function peakToDb(peak: number): number {
  return peak > 0 ? 20 * Math.log10(peak) : -Infinity;
}

/** Fraction (0–1) of the meter height for a dBFS value. */
export function meterFraction(db: number): number {
  if (!Number.isFinite(db) || db <= METER_FLOOR_DB) return 0;
  return Math.min((db - METER_FLOOR_DB) / (METER_CEIL_DB - METER_FLOOR_DB), 1);
}

/** Displayed level after `dtS` seconds: jumps up instantly, falls at a fixed rate. */
export function fallTowards(shownDb: number, peakDb: number, dtS: number): number {
  const fallen = Number.isFinite(shownDb) ? shownDb - FALL_DB_PER_S * dtS : -Infinity;
  return Math.max(peakDb, fallen);
}

interface Entry {
  canvas: HTMLCanvasElement;
  led: HTMLElement | null;
  shown: [number, number];
}

const entries = new Map<string, Entry>();
/** Clip indicators stay lit until clicked or the mixer is reset (a one-frame flash is invisible). */
const clipLatch = new Map<string, boolean>();
/**
 * After a clear, the analysers still hold up to one window (2048 samples ≈ 43 ms) of the audio
 * that clipped; clip detection waits this long so a reset is not undone by that history.
 */
const CLEAR_GRACE_MS = 80;
let clearedAt = -Infinity;
let frame = 0;
let last = 0;

function paint(entry: Entry, name: string) {
  const { canvas } = entry;
  const ratio = window.devicePixelRatio || 1;
  const width = Math.round(canvas.clientWidth * ratio);
  const height = Math.round(canvas.clientHeight * ratio);
  if (canvas.width !== width || canvas.height !== height) {
    canvas.width = width;
    canvas.height = height;
  }
  const g = canvas.getContext("2d");
  if (!g) return;
  g.clearRect(0, 0, width, height);
  g.fillStyle = "rgba(255,255,255,0.06)";
  g.fillRect(0, 0, width, height);
  const bar = Math.max(1, Math.floor((width - ratio) / 2));
  const zero = height - meterFraction(0) * height;
  const warn = height - meterFraction(-6) * height;
  entry.shown.forEach((db, channel) => {
    const top = height - meterFraction(db) * height;
    const x = channel * (bar + ratio);
    // Green below −6 dBFS, amber up to 0 dBFS, red above.
    g.fillStyle = "#22c55e";
    g.fillRect(x, Math.max(top, warn), bar, height - Math.max(top, warn));
    if (top < warn) {
      g.fillStyle = "#f59e0b";
      g.fillRect(x, Math.max(top, zero), bar, warn - Math.max(top, zero));
    }
    if (top < zero) {
      g.fillStyle = "#ef4444";
      g.fillRect(x, top, bar, zero - top);
    }
  });
  g.fillStyle = "rgba(255,255,255,0.35)";
  g.fillRect(0, zero, width, ratio); // 0 dBFS line
  if (entry.led) {
    const clipped = clipLatch.get(name) === true;
    if (entry.led.dataset.clip !== String(clipped)) entry.led.dataset.clip = String(clipped);
  }
}

function tick(now: number) {
  const dt = last ? Math.min((now - last) / 1000, 0.1) : 0;
  last = now;
  for (const [name, entry] of entries) {
    const reading = audioEngine.playing ? audioEngine.meter(name) : null;
    const left = reading?.left ?? 0;
    const right = reading?.right ?? 0;
    if ((left > CLIP_LEVEL || right > CLIP_LEVEL) && now - clearedAt > CLEAR_GRACE_MS) clipLatch.set(name, true);
    entry.shown = [fallTowards(entry.shown[0], peakToDb(left), dt), fallTowards(entry.shown[1], peakToDb(right), dt)];
    paint(entry, name);
  }
  frame = entries.size > 0 ? requestAnimationFrame(tick) : 0;
}

/** Registers a meter canvas (and its clip LED) for a layer name or MASTER_METER; returns unregister. */
export function registerMeter(name: string, canvas: HTMLCanvasElement, led: HTMLElement | null): () => void {
  const entry: Entry = { canvas, led, shown: [-Infinity, -Infinity] };
  entries.set(name, entry);
  paint(entry, name);
  if (!frame) {
    last = 0;
    frame = requestAnimationFrame(tick);
  }
  return () => {
    if (entries.get(name) === entry) entries.delete(name);
    if (entries.size === 0 && frame) {
      cancelAnimationFrame(frame);
      frame = 0;
    }
  };
}

export function clearClip(name?: string): void {
  clearedAt = performance.now();
  if (name === undefined) clipLatch.clear();
  else clipLatch.delete(name);
  for (const [n, entry] of entries) if (name === undefined || n === name) paint(entry, n);
}

/** Latched clip state per meter (in-app verification and UI). */
export function clipState(): Record<string, boolean> {
  return Object.fromEntries(clipLatch);
}
