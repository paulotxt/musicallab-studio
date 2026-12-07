import { describe, expect, it } from "vitest";

import {
  clampTime,
  formatClock,
  initialState,
  normalizeLoop,
  positionAt,
  reachedEnd,
  type TransportState,
} from "./transport";

const playing = (over: Partial<TransportState>): TransportState => ({
  ...initialState(100),
  playing: true,
  ...over,
});

describe("transport math", () => {
  it("paused position is the anchor", () => {
    expect(positionAt({ ...initialState(100), anchorPosition: 12 }, 999)).toBe(12);
  });

  it("advances with the audio clock from the anchor", () => {
    const s = playing({ anchorPosition: 10, anchorClock: 50 });
    expect(positionAt(s, 50)).toBe(10);
    expect(positionAt(s, 52.5)).toBeCloseTo(12.5);
    expect(positionAt(s, 49)).toBe(10); // clock before anchor never goes backwards
  });

  it("stops at the duration and reports the end", () => {
    const s = playing({ anchorPosition: 95, anchorClock: 0 });
    expect(positionAt(s, 10)).toBe(100);
    expect(reachedEnd(s, 10)).toBe(true);
    expect(reachedEnd(s, 2)).toBe(false);
  });

  it("wraps inside a loop like AudioBufferSourceNode", () => {
    const s = playing({ anchorPosition: 12, anchorClock: 0, loop: { start: 10, end: 14 } });
    expect(positionAt(s, 1)).toBeCloseTo(13);
    expect(positionAt(s, 2)).toBeCloseTo(10);
    expect(positionAt(s, 3.5)).toBeCloseTo(11.5);
    expect(positionAt(s, 2 + 4 * 25 + 1)).toBeCloseTo(11); // many loops later
    expect(reachedEnd(s, 1000)).toBe(false);
  });

  it("normalizes loops: ordered, clamped, minimum length", () => {
    expect(normalizeLoop({ start: 20, end: 5 }, 100)).toEqual({ start: 5, end: 20 });
    expect(normalizeLoop({ start: 90, end: 150 }, 100)).toEqual({ start: 90, end: 100 });
    expect(normalizeLoop({ start: 3, end: 3.01 }, 100)).toBeNull();
    expect(normalizeLoop(null, 100)).toBeNull();
  });

  it("clamps times", () => {
    expect(clampTime(-3, 10)).toBe(0);
    expect(clampTime(30, 10)).toBe(10);
    expect(clampTime(Number.NaN, 10)).toBe(0);
  });

  it("formats clock time", () => {
    expect(formatClock(0)).toBe("0:00.0");
    expect(formatClock(65.44)).toBe("1:05.4");
    expect(formatClock(-1)).toBe("0:00.0");
  });
});
