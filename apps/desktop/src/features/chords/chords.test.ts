import type { ChordSegment, KeyRegion, MusicalKey } from "@musicallab/shared-types";
import { describe, expect, it } from "vitest";

import { barEdges, bars, buildChart, chartFileName, type ChartInput } from "./chordChart";
import { chordSymbol, keyAt, keyName, keySymbol, parseChord, spellingAt, spellingFor } from "./chordNames";
import { chordStep, currentAndNext, indexAt, sectionStep } from "./chordNav";

const region = (start: number, end: number, pc: number, mode: "major" | "minor" = "major"): KeyRegion => ({
  start, end, pc, mode, key: "", tonic: "", confidence: 0.8,
});
const C_MAJOR: MusicalKey = { key: "C:maj", tonic: "C", pc: 0, mode: "major", score: 0.9, confidence: 0.7, candidates: [] };

describe("chord names", () => {
  it("parses Harte labels", () => {
    expect(parseChord("C:maj")).toEqual({ root: 0, quality: "maj", bass: null });
    expect(parseChord("G:maj/3")).toEqual({ root: 7, quality: "maj", bass: 11 });
    expect(parseChord("Eb:min7/b7")).toEqual({ root: 3, quality: "min7", bass: 1 });
    expect(parseChord("N")).toBeNull();
    expect(parseChord("C:weird")).toBeNull();
    expect(parseChord("H:maj")).toBeNull();
    expect(parseChord("C:maj/9")).toBeNull();
  });

  it("writes Brazilian chord symbols", () => {
    const cases: [string, string][] = [
      ["C:maj", "C"], ["A:min", "Am"], ["G:7", "G7"], ["C:maj7", "C7M"], ["D:min7", "Dm7"],
      ["B:hdim7", "Bm7(b5)"], ["B:dim", "B°"], ["B:dim7", "B°7"], ["C:aug", "C+"], ["G:9", "G7(9)"],
      ["F:maj9", "F7M(9)"], ["A:min9", "Am7(9)"], ["G:sus4(b7)", "G7sus4"], ["D:sus2", "Dsus2"],
      ["G:maj/3", "G/B"], ["C:maj/5", "C/G"], ["A:min/b3", "Am/C"], ["N", ""],
    ];
    for (const [label, symbol] of cases) expect(chordSymbol(label, 0, "flat")).toBe(symbol);
  });

  it("transposes and spells by key", () => {
    expect(chordSymbol("C:maj", 2, "sharp")).toBe("D");
    expect(chordSymbol("G:maj/3", 2, "sharp")).toBe("A/C#");
    expect(chordSymbol("G:maj/3", 3, "flat")).toBe("Bb/D");
    expect(chordSymbol("C#:dim", 0, "flat")).toBe("Db°");
    expect(chordSymbol("C#:dim", 0, "sharp")).toBe("C#°");
    expect(chordSymbol("C:maj", -1, "sharp")).toBe("B");
    expect(chordSymbol("C:maj", 12, "flat")).toBe("C");
  });

  it("picks sharps or flats from the key signature", () => {
    expect(spellingFor(2, "major")).toBe("sharp"); // D
    expect(spellingFor(4, "minor")).toBe("sharp"); // Em (G)
    expect(spellingFor(5, "major")).toBe("flat"); // F
    expect(spellingFor(2, "minor")).toBe("flat"); // Dm (F)
    expect(spellingFor(0, "major")).toBe("flat"); // C: borrowed chords are Bb, Eb, Ab
    expect(spellingFor(6, "major")).toBe("sharp"); // F#
    expect(keySymbol({ pc: 10, mode: "major" }, 0)).toBe("Bb");
    expect(keySymbol({ pc: 9, mode: "minor" }, 1)).toBe("Bbm");
    expect(keySymbol({ pc: 9, mode: "minor" }, -2)).toBe("Gm");
    expect(keyName({ pc: 0, mode: "major" }, 2)).toBe("D maior");
    expect(keyName({ pc: 9, mode: "minor" }, 0)).toBe("A menor");
  });

  it("follows key regions over time", () => {
    const keys = [region(0, 134.5, 0), region(134.5, 250, 2)];
    expect(keyAt(keys, 10)?.pc).toBe(0);
    expect(keyAt(keys, 134.5)?.pc).toBe(2);
    expect(spellingAt(keys, 200, 0)).toBe("sharp");
    expect(spellingAt(keys, 10, 0)).toBe("flat");
    expect(spellingAt([], 10, 0)).toBe("neutral");
  });
});

function chart(overrides: Partial<ChartInput> = {}): ChartInput {
  // 2 s bars (4 beats of 0.5 s) from 1 s; C F C F | Am G Dm G, key change to D at 17 s.
  const labels = ["C:maj", "F:maj", "C:maj", "F:maj", "A:min", "G:maj", "D:min", "G:maj", "D:maj", "D:maj"];
  const chords: ChordSegment[] = [{ start: 0, end: 1, label: "N", confidence: 0.9 }];
  labels.forEach((label, i) => chords.push({ start: 1 + 2 * i, end: 3 + 2 * i, label, confidence: 0.9 }));
  return {
    title: "Laços",
    chords,
    key: C_MAJOR,
    keys: [{ ...region(0, 17, 0), key: "C:maj" }, { ...region(17, 21, 2), key: "D:maj" }],
    sections: [{ start: 0, end: 1, label: "A" }, { start: 1, end: 9, label: "B" }, { start: 9, end: 21, label: "C" }],
    downbeats: Array.from({ length: 10 }, (_, i) => 1 + 2 * i),
    beatsPerBar: 4,
    bpm: 120,
    duration: 21,
    pitchShift: 0,
    chartShift: 0,
    ...overrides,
  };
}

describe("chord chart", () => {
  it("splits the song into bars with a pickup", () => {
    expect(barEdges([1, 3, 5], 7)).toEqual([[0, 1], [1, 3], [3, 5], [5, 7]]);
    expect(barEdges([0.1, 2], 4)).toEqual([[0.1, 2], [2, 4]]); // tiny pickup dropped
    expect(barEdges([], 4)).toEqual([[0, 4]]);
  });

  it("lists the chords of each bar, ignoring flickers shorter than 40% of a beat", () => {
    const input = chart();
    input.chords.splice(3, 0, { start: 4.9, end: 5.05, label: "E:min", confidence: 0.3 }); // 0.15 s blip
    const list = bars(input);
    expect(list[0]!.chords).toEqual(["N.C."]);
    expect(list.slice(1, 5).map((b) => b.chords.join(" "))).toEqual(["C", "F", "C", "F"]);
    // a chord starting 0.15 s before the first downbeat is not "in" the 1 s pickup (beat = 0.5 s)
    const early = chart();
    early.chords[0] = { start: 0, end: 0.85, label: "N", confidence: 0.9 };
    early.chords[1] = { ...early.chords[1]!, start: 0.85 };
    expect(bars(early)[0]!.chords).toEqual(["N.C."]);
    // a bar with two chords, half each
    const half = bars(chart({ downbeats: [1, 5, 9] }));
    expect(half[1]!.chords).toEqual(["C", "F"]);
  });

  it("writes header, sections and key changes, transposed", () => {
    const text = buildChart(chart());
    const lines = text.split("\r\n");
    expect(lines[0]).toBe("Laços");
    expect(text).toContain("Tom: C maior (também: D maior)");
    expect(text).toContain("Andamento: 120 BPM · 4 tempos por compasso · 11 compassos");
    expect(lines).toContain("[A] 0:00");
    expect(lines).toContain("[B] 0:01");
    expect(lines).toContain("[C] 0:09");
    expect(lines).toContain("(Tom: D maior)");
    expect(text).toContain("| C           | F           | C           | F           |");
    expect(text).toContain("| Am          | G           | Dm          | G           |");
    expect(text).not.toContain("Transposição");

    const up = buildChart(chart({ pitchShift: 1, chartShift: 1 }));
    expect(up).toContain("Tom: D maior (também: E maior)");
    expect(up).toContain("Transposição: +2 semitom(ns): tom da reprodução +1 + ajuste da cifra +1 (original: C maior)");
    expect(up).toContain("| D           | G           | D           | G           |");
    expect(up).toContain("| Bm          | A           | Em          | A           |");
    expect(up).toContain("| E           | E           |"); // D region, +2: E, sharps
  });

  it("makes a safe file name", () => {
    expect(chartFileName('Laços: "ao vivo"?', 0, C_MAJOR)).toBe("Laços ao vivo (C).txt");
    expect(chartFileName("..", 0, null)).toBe("cifra.txt");
    expect(chartFileName("x", 2, { ...C_MAJOR, pc: 9, mode: "minor" })).toBe("x (Bm).txt");
  });
});

describe("chord navigation", () => {
  const seg = (start: number, end: number, label: string): ChordSegment => ({ start, end, label, confidence: 0.9 });
  const chords = [seg(0, 1, "N"), seg(1, 3, "C:maj"), seg(3, 5, "F:maj"), seg(5, 6, "N"), seg(6, 8, "G:maj")];

  it("finds the chord at a time and the next real chord", () => {
    expect(indexAt(chords, 0)).toBe(0);
    expect(indexAt(chords, 2.99)).toBe(1);
    expect(indexAt(chords, 3)).toBe(2);
    expect(indexAt(chords, 8)).toBe(-1);
    expect(currentAndNext(chords, 0.5)).toEqual({ current: null, next: chords[1] });
    expect(currentAndNext(chords, 4)).toEqual({ current: chords[2], next: chords[4] }); // skips "N"
    expect(currentAndNext(chords, 7)).toEqual({ current: chords[4], next: null });
  });

  it("steps to the next/previous chord, restarting the current one first", () => {
    expect(chordStep(chords, 0, 1)).toBe(1);
    expect(chordStep(chords, 3.2, 1)).toBe(6); // the "N" at 5 is skipped
    expect(chordStep(chords, 7, 1)).toBeNull();
    expect(chordStep(chords, 4.5, -1)).toBe(3); // well into F: back to its start
    expect(chordStep(chords, 3.3, -1)).toBe(1); // just after F started: the chord before
    expect(chordStep(chords, 0.5, -1)).toBe(0);
    const sections = [{ start: 0, end: 4, label: "A" }, { start: 4, end: 8, label: "B" }];
    expect(sectionStep(sections, 1, 1)).toBe(4);
    expect(sectionStep(sections, 6, -1)).toBe(4);
    expect(sectionStep(sections, 4.2, -1)).toBe(0);
  });
});
