// Corrections of a detected beat grid (Phase 05). Pure functions: the result is sent whole to the
// engine (PUT /analyses/{id}/beats), which validates it and recomputes the tempo.

export interface Grid {
  beats: number[];
  downbeats: number[];
  beatsPerBar: number;
}

export const MIN_BEAT_INTERVAL_S = 0.1; // the engine's limit (600 BPM)
export const MAX_BEATS_PER_BAR = 12;

const round = (t: number) => Math.round(t * 1e6) / 1e6;

function nearestIndex(beats: number[], time: number): number {
  let best = 0;
  for (let i = 1; i < beats.length; i++) if (Math.abs(beats[i]! - time) < Math.abs(beats[best]! - time)) best = i;
  return best;
}

/** Downbeats every `beatsPerBar` beats, phased so that beat `anchor` (index) is a downbeat. */
export function barsFrom(beats: number[], anchor: number, beatsPerBar: number): number[] {
  const phase = ((anchor % beatsPerBar) + beatsPerBar) % beatsPerBar;
  return beats.filter((_, i) => i % beatsPerBar === phase);
}

/** Index of the first downbeat in `beats` (0 if none). */
function firstBarIndex(g: Grid): number {
  if (g.downbeats.length === 0) return 0;
  return nearestIndex(g.beats, g.downbeats[0]!);
}

/** "½×": the model counted twice too many beats. Keeps every other beat, on the bar phase. */
export function halveTempo(g: Grid): Grid {
  const anchor = firstBarIndex(g);
  const beats = g.beats.filter((_, i) => (i - anchor) % 2 === 0);
  const beatsPerBar = g.beatsPerBar % 2 === 0 ? g.beatsPerBar / 2 : g.beatsPerBar;
  const kept = beats.indexOf(g.beats[anchor]!);
  return { beats, downbeats: barsFrom(beats, Math.max(kept, 0), beatsPerBar), beatsPerBar };
}

/** "2×": the model found half the beats. Adds the midpoint of every interval. */
export function doubleTempo(g: Grid): Grid {
  const beats: number[] = [];
  g.beats.forEach((b, i) => {
    beats.push(b);
    const next = g.beats[i + 1];
    if (next !== undefined) beats.push(round((b + next) / 2));
  });
  const beatsPerBar = Math.min(g.beatsPerBar * 2, MAX_BEATS_PER_BAR);
  const anchor = beats.indexOf(g.beats[firstBarIndex(g)]!);
  return { beats, downbeats: barsFrom(beats, Math.max(anchor, 0), beatsPerBar), beatsPerBar };
}

/** Moves the whole grid by `deltaS` (nudge); beats pushed outside the song are dropped. */
export function shiftGrid(g: Grid, deltaS: number, duration: number): Grid {
  const inside = (t: number) => t >= 0 && t <= duration;
  return {
    beats: g.beats.map((b) => round(b + deltaS)).filter(inside),
    downbeats: g.downbeats.map((b) => round(b + deltaS)).filter(inside),
    beatsPerBar: g.beatsPerBar,
  };
}

/** "1º tempo aqui": the beat nearest `time` becomes a downbeat; bars follow every beatsPerBar. */
export function setDownbeatAt(g: Grid, time: number): Grid {
  if (g.beats.length === 0) return g;
  return { ...g, downbeats: barsFrom(g.beats, nearestIndex(g.beats, time), g.beatsPerBar) };
}

/** New meter, keeping the current first downbeat. */
export function setBeatsPerBar(g: Grid, beatsPerBar: number): Grid {
  const n = Math.min(Math.max(Math.round(beatsPerBar), 1), MAX_BEATS_PER_BAR);
  return { beats: g.beats, downbeats: barsFrom(g.beats, firstBarIndex(g), n), beatsPerBar: n };
}

/** Tempo (BPM) from tap times (song seconds); the last 8 taps, null with fewer than 4. */
export function tapBpm(taps: number[]): number | null {
  const recent = taps.slice(-8);
  if (recent.length < 4) return null;
  const intervals = recent.slice(1).map((t, i) => t - recent[i]!);
  if (intervals.some((d) => d <= 0)) return null;
  return 60 / (intervals.reduce((a, b) => a + b, 0) / intervals.length);
}

/**
 * A steady grid at `bpm` through the last tap (taps fall on beats; the first tap of the series is
 * taken as a downbeat), over the whole song.
 */
export function gridFromTaps(taps: number[], bpm: number, beatsPerBar: number, duration: number): Grid {
  const period = 60 / bpm;
  const last = taps.at(-1)!;
  const first = Math.max(0, last - Math.floor((last - 0) / period) * period);
  const beats: number[] = [];
  for (let t = first; t <= duration + 1e-9 && beats.length < 20_000; t += period) beats.push(round(t));
  const firstTap = taps.at(-Math.min(taps.length, 8))!;
  return { beats, downbeats: barsFrom(beats, nearestIndex(beats, firstTap), beatsPerBar), beatsPerBar };
}

/** True if the engine will accept the grid (spacing); the UI says so instead of sending it. */
export function tooDense(g: Grid): boolean {
  return g.beats.some((b, i) => i > 0 && b - g.beats[i - 1]! < MIN_BEAT_INTERVAL_S - 1e-9);
}
