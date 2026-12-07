import { describe, expect, it } from "vitest";

import {
  type ChannelMix,
  dbToGain,
  formatDb,
  formatPan,
  gainToDb,
  isAudible,
  layerGains,
  layerPans,
  MIN_DB,
  mixFromTrack,
  mixPatch,
  NEUTRAL_MIX,
  snapDb,
} from "./mix";

const STEMS = ["drums", "bass", "other", "vocals"];
const mix = (patch: Partial<Record<string, Partial<ChannelMix>>>) =>
  Object.fromEntries(STEMS.map((s) => [s, { ...NEUTRAL_MIX, ...patch[s] }]));
const heard = (channels: Record<string, ChannelMix>) => STEMS.filter((s) => isAudible(s, channels));

describe("dB conversions", () => {
  it("maps decibels to linear gain", () => {
    expect(dbToGain(0)).toBe(1);
    expect(dbToGain(6)).toBeCloseTo(1.9953, 4);
    expect(dbToGain(-12)).toBeCloseTo(0.2512, 4);
    expect(dbToGain(MIN_DB)).toBe(0);
    expect(dbToGain(-80)).toBe(0);
    expect(dbToGain(Number.NaN)).toBe(0);
  });

  it("maps gain back to decibels within the fader range", () => {
    expect(gainToDb(1)).toBe(0);
    expect(gainToDb(0.5)).toBeCloseTo(-6.02, 2);
    expect(gainToDb(0)).toBe(MIN_DB);
    expect(gainToDb(10)).toBe(6);
    expect(gainToDb(10, 0)).toBe(0);
  });

  it("snaps to the 0.5 dB grid and clamps", () => {
    expect(snapDb(-12.26)).toBe(-12.5);
    expect(snapDb(9)).toBe(6);
    expect(snapDb(-90)).toBe(MIN_DB);
    expect(snapDb(Number.POSITIVE_INFINITY)).toBe(MIN_DB);
  });

  it("formats readouts", () => {
    expect(formatDb(MIN_DB)).toBe("−∞");
    expect(formatDb(0)).toBe("0.0");
    expect(formatDb(-0.04)).toBe("0.0");
    expect(formatDb(-12)).toBe("−12.0");
    expect(formatDb(3.5)).toBe("+3.5");
    expect(formatPan(0)).toBe("C");
    expect(formatPan(-1)).toBe("L100");
    expect(formatPan(0.254)).toBe("R25");
  });
});

describe("mute and solo", () => {
  it("everything is heard by default", () => {
    expect(heard(mix({}))).toEqual(STEMS);
  });

  it("mutes several channels independently", () => {
    expect(heard(mix({ bass: { muted: true }, other: { muted: true } }))).toEqual(["drums", "vocals"]);
  });

  it("allows several solos at once", () => {
    expect(heard(mix({ vocals: { soloed: true }, bass: { soloed: true } }))).toEqual(["bass", "vocals"]);
  });

  it("mute wins over solo, and a muted solo still silences the others", () => {
    expect(heard(mix({ vocals: { soloed: true }, bass: { soloed: true, muted: true } }))).toEqual(["vocals"]);
    expect(heard(mix({ vocals: { soloed: true, muted: true } }))).toEqual([]);
  });

  it("unknown channels are neutral", () => {
    expect(isAudible("piano", {})).toBe(true);
  });
});

describe("layer gains", () => {
  it("original mode plays only the song", () => {
    expect(layerGains("original", STEMS, mix({ vocals: { gainDb: 6 } }), 0.8)).toEqual({
      original: 1,
      drums: 0,
      bass: 0,
      other: 0,
      vocals: 0,
    });
  });

  it("stems mode applies fader × mute/solo × anti-clipping compensation", () => {
    const gains = layerGains("stems", STEMS, mix({ vocals: { gainDb: -12 }, bass: { muted: true }, drums: { gainDb: MIN_DB } }), 0.8);
    expect(gains.original).toBe(0);
    expect(gains.other).toBeCloseTo(1.25);
    expect(gains.vocals).toBeCloseTo(0.2512 * 1.25, 4);
    expect(gains.bass).toBe(0);
    expect(gains.drums).toBe(0);
  });

  it("solo leaves the soloed channels at their own fader", () => {
    const gains = layerGains("stems", STEMS, mix({ vocals: { soloed: true, gainDb: 6 }, drums: { soloed: true } }), 1);
    expect(gains.vocals).toBeCloseTo(1.9953, 4);
    expect(gains.drums).toBe(1);
    expect(gains.bass).toBe(0);
    expect(gains.other).toBe(0);
  });

  it("an invalid output gain falls back to no compensation", () => {
    expect(layerGains("stems", ["vocals"], {}, 0).vocals).toBe(1);
  });

  it("pans follow the channels and the original stays centred", () => {
    expect(layerPans(STEMS, mix({ vocals: { pan: -1 } }))).toEqual({ original: 0, drums: 0, bass: 0, other: 0, vocals: -1 });
  });
});

describe("persistence helpers", () => {
  it("reads a track and normalises out-of-grid values", () => {
    expect(mixFromTrack({ gain_db: -3.3, pan: 2, muted: true, soloed: false })).toEqual({
      gainDb: -3.5,
      pan: 1,
      muted: true,
      soloed: false,
    });
  });

  it("patches only what changed", () => {
    expect(mixPatch(NEUTRAL_MIX, { ...NEUTRAL_MIX, pan: -0.5, soloed: true })).toEqual({ pan: -0.5, soloed: true });
    expect(mixPatch(NEUTRAL_MIX, NEUTRAL_MIX)).toEqual({});
  });
});
