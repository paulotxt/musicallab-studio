import { describe, expect, it } from "vitest";

import { columnPeak, timeAtX, xAtTime } from "./laneDraw";

describe("stem lane geometry", () => {
  const view = { scrollPx: 300, pxPerSec: 100 };

  it("maps pixels to the main waveform's time window and back", () => {
    expect(timeAtX(view, 0)).toBe(3);
    expect(timeAtX(view, 50)).toBe(3.5);
    expect(xAtTime(view, 3.5)).toBe(50);
    expect(xAtTime(view, 1)).toBe(-200); // scrolled out on the left
  });

  it("aggregates the peak pairs under a pixel", () => {
    // rate 4 pairs/s: pairs at 0, 0.25, 0.5, 0.75 s
    const peaks = [-0.1, 0.2, -0.5, 0.4, -0.3, 0.9, 0, 0.1];
    expect(columnPeak(peaks, 4, 0, 0.5)).toEqual([-0.5, 0.4]);
    expect(columnPeak(peaks, 4, 0.5, 1)).toEqual([-0.3, 0.9]);
  });

  it("reads at least one pair when zoomed past the peak resolution", () => {
    const peaks = [-0.1, 0.2, -0.5, 0.4];
    expect(columnPeak(peaks, 4, 0.26, 0.27)).toEqual([-0.5, 0.4]);
  });

  it("is empty outside the song", () => {
    const peaks = [-0.1, 0.2];
    expect(columnPeak(peaks, 4, 5, 6)).toEqual([0, 0]);
    expect(columnPeak(peaks, 4, -2, -1)).toEqual([0, 0]);
    expect(columnPeak([], 4, 0, 1)).toEqual([0, 0]);
  });
});
