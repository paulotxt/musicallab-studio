import { describe, expect, it } from "vitest";

import { snapToBeat, visibleTicks } from "./beatDraw";

const beats = [0.5, 1, 1.5, 2, 2.5, 3, 3.5, 4, 4.5];
const downbeats = [0.5, 2.5, 4.5];

describe("beat strip", () => {
  it("lists visible beats with bar numbers from the song start", () => {
    // 100 px/s, scrolled to 2 s, 200 px wide: 2..4 s.
    const ticks = visibleTicks({ scrollPx: 200, pxPerSec: 100 }, 200, beats, downbeats);
    expect(ticks.map((t) => t.time)).toEqual([2, 2.5, 3, 3.5, 4]);
    expect(ticks.map((t) => t.bar)).toEqual([null, 2, null, null, null]);
    expect(ticks[1]!.x).toBeCloseTo(50, 9);
  });

  it("snaps to the nearest beat within the tolerance only", () => {
    expect(snapToBeat(beats, 1.04, 0.08)).toBe(1);
    expect(snapToBeat(beats, 1.3, 0.08)).toBe(1.3);
    expect(snapToBeat(beats, 1.24, 0.3)).toBe(1);
    expect(snapToBeat([], 1, 1)).toBe(1);
  });
});
