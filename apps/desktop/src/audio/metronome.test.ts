import { describe, expect, it } from "vitest";

import { type BeatGrid, clicksBetween, countInPlan, lowerBound } from "./metronome";
import type { TransportState } from "./transport";

/** 120 BPM in 4/4: a beat every 0.5 s from 0.25 s, downbeats every 2 s. */
function grid(duration = 20): BeatGrid {
  const beats: number[] = [];
  for (let t = 0.25; t < duration; t += 0.5) beats.push(Math.round(t * 1000) / 1000);
  return { beats, downbeats: beats.filter((_, i) => i % 4 === 0), beatsPerBar: 4 };
}

function playing(over: Partial<TransportState> = {}): TransportState {
  return {
    duration: 20,
    playing: true,
    anchorPosition: 0,
    anchorClock: 10,
    rate: 1,
    leadRate: 0,
    loop: null,
    ...over,
  };
}

const clocks = (clicks: { clock: number }[]) => clicks.map((c) => Math.round(c.clock * 1e6) / 1e6);

describe("metronome", () => {
  it("lowerBound finds the first value at or after", () => {
    expect(lowerBound([1, 2, 3], 2)).toBe(1);
    expect(lowerBound([1, 2, 3], 2.5)).toBe(2);
    expect(lowerBound([1, 2, 3], 9)).toBe(3);
    expect(lowerBound([], 1)).toBe(0);
  });

  it("schedules beats at normal speed with accents on downbeats", () => {
    const clicks = clicksBetween(playing(), grid(), 10, 12);
    expect(clocks(clicks)).toEqual([10.25, 10.75, 11.25, 11.75]);
    expect(clicks.map((c) => c.accent)).toEqual([true, false, false, false]);
    expect(clicks[0]!.song).toBe(0.25);
  });

  it("follows the playback speed", () => {
    const clicks = clicksBetween(playing({ rate: 0.5 }), grid(), 10, 12);
    // 0.5 song seconds per beat at half speed = 1 clock second.
    expect(clocks(clicks)).toEqual([10.5, 11.5]);
  });

  it("uses the previous speed before a change scheduled ahead", () => {
    // Speed change to 0.5 at clock 10 (song 4.0); before it the song ran at 1×.
    const t = playing({ anchorPosition: 4, anchorClock: 10, rate: 0.5, leadRate: 1 });
    expect(clocks(clicksBetween(t, grid(), 9, 11))).toEqual([9.25, 9.75, 10.5]);
  });

  it("does not click before playback starts (count-in lead)", () => {
    const t = playing({ anchorPosition: 0, anchorClock: 10 });
    expect(clocks(clicksBetween(t, grid(), 8, 10.5))).toEqual([10.25]);
  });

  it("wraps at the loop end", () => {
    const t = playing({ anchorPosition: 1, anchorClock: 10, loop: { start: 1, end: 2 } });
    const clicks = clicksBetween(t, grid(), 10, 12);
    // Beats 1.25, 1.75 per pass; one pass per clock second.
    expect(clocks(clicks)).toEqual([10.25, 10.75, 11.25, 11.75]);
    expect(clicks.map((c) => c.song)).toEqual([1.25, 1.75, 1.25, 1.75]);
  });

  it("returns nothing when paused or with an empty grid", () => {
    expect(clicksBetween(playing({ playing: false }), grid(), 10, 12)).toEqual([]);
    expect(clicksBetween(playing(), { beats: [], downbeats: [], beatsPerBar: 4 }, 10, 12)).toEqual([]);
  });

  it("count-in lands the first beat one beat after the last click", () => {
    const plan = countInPlan(grid(), 0.25, 1, 1, 5)!;
    expect(clocks(plan.clicks)).toEqual([5, 5.5, 6, 6.5]);
    expect(plan.clicks.map((c) => c.accent)).toEqual([true, false, false, false]);
    // Starting at song 0.25 (a beat): playback starts at clock 7, the beat sounds at 7.
    expect(plan.startClock).toBeCloseTo(7, 9);
  });

  it("count-in between beats starts so the next beat is on time", () => {
    const plan = countInPlan(grid(), 0.0, 1, 1, 5)!;
    // Next beat 0.25 song seconds after the start: playback starts 0.25 s early.
    expect(plan.startClock).toBeCloseTo(6.75, 9);
  });

  it("count-in scales with speed and bars", () => {
    const plan = countInPlan(grid(), 0.25, 0.5, 2, 0)!;
    expect(plan.clicks).toHaveLength(8);
    expect(plan.clicks[1]!.clock).toBeCloseTo(1, 9);
    expect(plan.startClock).toBeCloseTo(8, 9);
    expect(countInPlan(grid(), 0.25, 1, 0, 0)).toBeNull();
    expect(countInPlan(grid(), 50, 1, 1, 0)).toBeNull();
  });
});
