import { describe, expect, it } from "vitest";

import { fallTowards, meterFraction, peakToDb } from "./meters";

describe("meter scale", () => {
  it("converts peaks to dBFS", () => {
    expect(peakToDb(1)).toBe(0);
    expect(peakToDb(0.5)).toBeCloseTo(-6.02, 2);
    expect(peakToDb(0)).toBe(-Infinity);
  });

  it("maps −60…+6 dBFS onto the meter height", () => {
    expect(meterFraction(-Infinity)).toBe(0);
    expect(meterFraction(-60)).toBe(0);
    expect(meterFraction(0)).toBeCloseTo(60 / 66);
    expect(meterFraction(12)).toBe(1);
  });

  it("rises instantly and falls at a fixed rate", () => {
    expect(fallTowards(-30, -6, 0.016)).toBe(-6);
    expect(fallTowards(-6, -Infinity, 0.5)).toBeCloseTo(-18);
    expect(fallTowards(-Infinity, -Infinity, 0.1)).toBe(-Infinity);
  });
});
