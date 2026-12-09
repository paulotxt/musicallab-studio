import { describe, expect, it } from "vitest";

import { PlayerCore } from "./pcmPlayerCore";

const B = 100; // block frames
const TOTAL = 1000;
const CH = 4; // two layers

/** Block k: channel c holds value (frame + 1) * (c + 1), so any sample says where it came from. */
function block(k: number): Float32Array[] {
  return [...Array(CH)].map((_, c) => Float32Array.from({ length: B }, (_, i) => (k * B + i + 1) * (c + 1)));
}

function loaded(indices: number[] = [...Array(TOTAL / B).keys()]): PlayerCore {
  const core = new PlayerCore(B);
  for (const k of indices) core.handle({ type: "block", index: k, channels: block(k) });
  return core;
}

/** Renders `quanta` quanta of 128 frames from output frame `start`; returns channel 0 and 3. */
function render(core: PlayerCore, start: number, quanta: number, n = 128): { c0: number[]; c3: number[] } {
  const c0: number[] = [];
  const c3: number[] = [];
  for (let q = 0; q < quanta; q++) {
    const out = [...Array(CH)].map(() => new Float32Array(n).fill(Number.NaN));
    core.render(out, start + q * n);
    c0.push(...out[0]!);
    c3.push(...out[3]!);
  }
  return { c0, c3 };
}

const song = (frame: number) => frame + 1; // channel 0 value of a song frame

describe("PlayerCore", () => {
  it("plays the PCM bit for bit across block seams from the exact start frame", () => {
    const core = loaded();
    core.handle({ type: "play", output: 1050, input: 37, loopStart: 0, loopEnd: 0, total: TOTAL });
    const { c0, c3 } = render(core, 1024, 4);
    // Before the start: silence. From output frame 1050: song frame 37, 38, ... (3 seams crossed).
    expect(c0.slice(0, 26)).toEqual(new Array(26).fill(0));
    const played = c0.slice(26);
    expect(played).toEqual(played.map((_, i) => song(37 + i)));
    expect(c3.slice(26)).toEqual(played.map((v) => v * 4));
    expect(core.report(1536).underruns).toBe(0);
  });

  it("wraps a loop on the exact frame", () => {
    const core = loaded();
    core.handle({ type: "play", output: 0, input: 250, loopStart: 200, loopEnd: 330, total: TOTAL });
    const { c0 } = render(core, 0, 3);
    const expected = c0.map((_, i) => song(200 + ((250 - 200 + i) % 130)));
    expect(c0).toEqual(expected);
    expect(core.positionAt(80)).toBe(200);
  });

  it("a late start keeps the mapping: the first frames are skipped, not delayed", () => {
    const core = loaded();
    core.handle({ type: "play", output: 500, input: 10, loopStart: 0, loopEnd: 0, total: TOTAL });
    const { c0 } = render(core, 640, 1); // message handled after its time
    expect(c0).toEqual(c0.map((_, i) => song(10 + 140 + i)));
  });

  it("plays silence for a missing block and counts it, without shifting later blocks", () => {
    const core = loaded([0, 2]);
    core.handle({ type: "play", output: 0, input: 50, loopStart: 0, loopEnd: 0, total: TOTAL });
    const { c0 } = render(core, 0, 2);
    expect(c0.slice(0, 50)).toEqual(c0.slice(0, 50).map((_, i) => song(50 + i)));
    expect(c0.slice(50, 150)).toEqual(new Array(100).fill(0)); // block 1 missing
    expect(c0.slice(150, 250)).toEqual([...Array(100).keys()].map((i) => song(200 + i)));
    expect(c0.slice(250)).toEqual(new Array(6).fill(0)); // block 3 missing too
    expect(core.report(256).underruns).toBe(106);
  });

  it("stops at the end of the song without counting underruns", () => {
    const core = loaded();
    core.handle({ type: "play", output: 0, input: 950, loopStart: 0, loopEnd: 0, total: TOTAL });
    const { c0 } = render(core, 0, 1);
    expect(c0.slice(0, 50)).toEqual(c0.slice(0, 50).map((_, i) => song(950 + i)));
    expect(c0.slice(50)).toEqual(new Array(78).fill(0));
    expect(core.report(128).underruns).toBe(0);
  });

  it("a stop now and a play later both happen; a new event replaces later ones only", () => {
    const core = loaded();
    core.handle({ type: "play", output: 0, input: 0, loopStart: 0, loopEnd: 0, total: TOTAL });
    core.handle({ type: "stop", output: 10 });
    core.handle({ type: "play", output: 20, input: 500, loopStart: 0, loopEnd: 0, total: TOTAL });
    const { c0 } = render(core, 0, 1, 32);
    expect(c0.slice(0, 10)).toEqual([...Array(10).keys()].map(song));
    expect(c0.slice(10, 20)).toEqual(new Array(10).fill(0));
    expect(c0.slice(20)).toEqual([...Array(12).keys()].map((i) => song(500 + i)));
    core.handle({ type: "play", output: 100, input: 0, loopStart: 0, loopEnd: 0, total: TOTAL });
    core.handle({ type: "stop", output: 90 }); // removes the play at 100
    render(core, 32, 3, 32);
    expect(core.report(128).position).toBe(-1);
  });

  it("drop and clear release blocks", () => {
    const core = loaded();
    core.handle({ type: "drop", indices: [0, 1, 2] });
    expect(core.report(0).blocks).toBe(7);
    core.handle({ type: "clear" });
    expect(core.report(0).blocks).toBe(0);
  });
});
