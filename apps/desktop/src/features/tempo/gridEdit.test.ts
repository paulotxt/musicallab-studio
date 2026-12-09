import { describe, expect, it } from "vitest";

import {
  barsFrom,
  doubleTempo,
  type Grid,
  gridFromTaps,
  halveTempo,
  setBeatsPerBar,
  setDownbeatAt,
  shiftGrid,
  tapBpm,
  tooDense,
} from "./gridEdit";

const beats = (n: number, period = 0.5, start = 0) => Array.from({ length: n }, (_, i) => start + i * period);
const grid = (b: number[], bpb = 4, anchor = 0): Grid => ({ beats: b, downbeats: barsFrom(b, anchor, bpb), beatsPerBar: bpb });

describe("beat grid corrections", () => {
  it("halves on the bar phase and keeps the downbeats", () => {
    const g = grid(beats(16), 4, 1); // downbeats at indices 1, 5, 9, 13
    const h = halveTempo(g);
    expect(h.beats).toEqual([0.5, 1.5, 2.5, 3.5, 4.5, 5.5, 6.5, 7.5]);
    expect(h.beatsPerBar).toBe(2);
    expect(h.downbeats).toEqual([0.5, 2.5, 4.5, 6.5]);
  });

  it("doubles with midpoints and keeps the bar start", () => {
    const d = doubleTempo(grid(beats(5, 1), 4, 0));
    expect(d.beats).toEqual([0, 0.5, 1, 1.5, 2, 2.5, 3, 3.5, 4]);
    expect(d.beatsPerBar).toBe(8);
    expect(d.downbeats).toEqual([0, 4]);
  });

  it("shifts and drops beats leaving the song", () => {
    const s = shiftGrid(grid(beats(4, 1)), -0.01, 10);
    expect(s.beats).toEqual([0.99, 1.99, 2.99]);
    expect(s.downbeats).toEqual([]);
    expect(shiftGrid(grid(beats(3, 1)), 0.25, 2.1).beats).toEqual([0.25, 1.25]);
  });

  it("sets the downbeat at the nearest beat and re-phases the bars", () => {
    const g = setDownbeatAt(grid(beats(12)), 1.1); // nearest beat 1.0 (index 2)
    expect(g.downbeats).toEqual([1, 3, 5]);
  });

  it("changes the meter keeping the first downbeat", () => {
    const g = setBeatsPerBar(grid(beats(12), 4, 2), 3);
    expect(g.beatsPerBar).toBe(3);
    expect(g.downbeats).toEqual([1, 2.5, 4, 5.5]);
  });

  it("tap tempo: BPM from recent taps and a steady grid through the last tap", () => {
    expect(tapBpm([1, 1.5, 2])).toBeNull();
    const taps = [10, 10.5, 11, 11.5, 12];
    expect(tapBpm(taps)).toBeCloseTo(120);
    const g = gridFromTaps(taps, 120, 4, 20);
    expect(g.beats[0]).toBeCloseTo(0);
    expect(g.beats).toContain(12);
    expect(g.beats.at(-1)).toBeCloseTo(20);
    expect(g.downbeats).toContain(10);
  });

  it("flags grids the engine would reject", () => {
    expect(tooDense(grid([0, 0.05, 1]))).toBe(true);
    expect(tooDense(grid(beats(4)))).toBe(false);
  });
});
