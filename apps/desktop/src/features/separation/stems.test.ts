import { describe, expect, it } from "vitest";

import { layerLevels, stemLabel } from "./stems";

describe("layerLevels", () => {
  const stems = ["drums", "bass", "other", "vocals"];

  it("original mode silences every stem", () => {
    expect(layerLevels("original", stems, {}, 1)).toEqual({ original: 1, drums: 0, bass: 0, other: 0, vocals: 0 });
  });

  it("stems mode undoes the anti-clipping gain and honours toggles", () => {
    const levels = layerLevels("stems", stems, { bass: false }, 0.8);
    expect(levels.original).toBe(0);
    expect(levels.bass).toBe(0);
    expect(levels.vocals).toBeCloseTo(1.25);
    expect(levels.drums).toBeCloseTo(1.25);
  });

  it("labels known stems in Portuguese", () => {
    expect(stemLabel("vocals")).toBe("Voz");
    expect(stemLabel("piano")).toBe("Piano");
    expect(stemLabel("xyz")).toBe("xyz");
  });
});
