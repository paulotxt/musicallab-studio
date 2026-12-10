// Chord and key names for display (Phase 06): parse the engine's Harte labels ("C:maj", "A:min7",
// "G:maj/3"), transpose them, spell the notes for the key (sharps in sharp keys, flats in flat
// keys) and write them as Brazilian chord symbols (C, Am, G7, C7M, Bm7(b5), B°, G/B).

import type { KeyRegion, MusicalKey } from "@musicallab/shared-types";

const SHARP_NAMES = ["C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B"] as const;
const FLAT_NAMES = ["C", "Db", "D", "Eb", "E", "F", "Gb", "G", "Ab", "A", "Bb", "B"] as const;
/** Without a key: the most common spelling of each black key. */
const NEUTRAL_NAMES = ["C", "C#", "D", "Eb", "E", "F", "F#", "G", "Ab", "A", "Bb", "B"] as const;

export type Spelling = "sharp" | "flat" | "neutral";

const ROOTS: Record<string, number> = {
  C: 0, "C#": 1, Db: 1, D: 2, "D#": 3, Eb: 3, E: 4, F: 5, "F#": 6, Gb: 6, G: 7, "G#": 8, Ab: 8, A: 9, "A#": 10, Bb: 10, B: 11, Cb: 11,
};
const DEGREES: Record<string, number> = {
  "1": 0, b2: 1, "2": 2, b3: 3, "3": 4, "4": 5, b5: 6, "5": 7, "#5": 8, b6: 8, "6": 9, b7: 10, "7": 11,
};
/** Harte quality -> symbol suffix. "9" is the dominant ninth (C7(9)); in Brazil "C9" means add9. */
const SUFFIX: Record<string, string> = {
  maj: "", min: "m", dim: "°", aug: "+", sus2: "sus2", sus4: "sus4", "sus4(b7)": "7sus4",
  "7": "7", maj7: "7M", min7: "m7", dim7: "°7", hdim7: "m7(b5)",
  "9": "7(9)", maj9: "7M(9)", min9: "m7(9)", "11": "11", "13": "13",
};
const MINOR_QUALITIES = new Set(["min", "min7", "min9", "hdim7", "dim", "dim7"]);

export interface ParsedChord {
  root: number;
  quality: string;
  /** Pitch class of the bass note when it is not the root (inversion), else null. */
  bass: number | null;
}

/** null for "N"/"X" (no chord) and for anything the engine would never write. */
export function parseChord(label: string): ParsedChord | null {
  const colon = label.indexOf(":");
  if (colon < 0) return null;
  const root = ROOTS[label.slice(0, colon)];
  const rest = label.slice(colon + 1);
  const slash = rest.indexOf("/");
  const quality = slash < 0 ? rest : rest.slice(0, slash);
  const degree = slash < 0 ? null : rest.slice(slash + 1);
  if (root === undefined || !(quality in SUFFIX)) return null;
  if (degree === null) return { root, quality, bass: null };
  const interval = DEGREES[degree];
  if (interval === undefined) return null;
  return { root, quality, bass: interval === 0 ? null : (root + interval) % 12 };
}

export function mod12(n: number): number {
  return ((Math.round(n) % 12) + 12) % 12;
}

export function noteName(pc: number, spelling: Spelling): string {
  const names = spelling === "sharp" ? SHARP_NAMES : spelling === "flat" ? FLAT_NAMES : NEUTRAL_NAMES;
  return names[mod12(pc)]!;
}

/** Major keys written with flats (relative minors follow). C/Am too: their borrowed chords are Bb, Eb, Ab. */
const FLAT_MAJOR_KEYS = new Set([0, 5, 10, 3, 8, 1]);

export function spellingFor(tonicPc: number, mode: "major" | "minor"): Spelling {
  const major = mode === "major" ? mod12(tonicPc) : mod12(tonicPc + 3);
  return FLAT_MAJOR_KEYS.has(major) ? "flat" : "sharp";
}

/** Chord symbol, transposed by `shift` semitones; "" for no chord. */
export function chordSymbol(label: string, shift: number, spelling: Spelling): string {
  const chord = parseChord(label);
  if (!chord) return label === "N" || label === "X" ? "" : label;
  const name = noteName(chord.root + shift, spelling) + SUFFIX[chord.quality];
  return chord.bass === null ? name : `${name}/${noteName(chord.bass + shift, spelling)}`;
}

export function isMinorChord(label: string): boolean {
  const chord = parseChord(label);
  return chord !== null && MINOR_QUALITIES.has(chord.quality);
}

/** "C", "Am", transposed. */
export function keySymbol(key: Pick<MusicalKey, "pc" | "mode">, shift: number): string {
  const pc = key.pc + shift;
  return noteName(pc, spellingFor(pc, key.mode)) + (key.mode === "minor" ? "m" : "");
}

/** "C maior", "A menor", transposed. */
export function keyName(key: Pick<MusicalKey, "pc" | "mode">, shift: number): string {
  const pc = key.pc + shift;
  return `${noteName(pc, spellingFor(pc, key.mode))} ${key.mode === "major" ? "maior" : "menor"}`;
}

/** The key region sounding at `time` (the last one at or before it). */
export function keyAt(keys: KeyRegion[], time: number): KeyRegion | null {
  let found: KeyRegion | null = null;
  for (const region of keys) {
    if (region.start <= time + 1e-6) found = region;
    else break;
  }
  return found ?? keys[0] ?? null;
}

/** Spelling of a chord at `time`: by the (transposed) key region it falls in. */
export function spellingAt(keys: KeyRegion[], time: number, shift: number): Spelling {
  const region = keyAt(keys, time);
  return region ? spellingFor(region.pc + shift, region.mode) : "neutral";
}

/** "+2", "−3", "0": a semitone offset. */
export function formatShift(semitones: number): string {
  if (semitones === 0) return "0";
  return `${semitones > 0 ? "+" : "−"}${Math.abs(semitones)}`;
}

/** Chart-only transposition range (the pitch control has its own ±12). */
export const MAX_CHART_SHIFT = 11;

export function clampChartShift(n: number): number {
  return Math.min(Math.max(Math.round(n), -MAX_CHART_SHIFT), MAX_CHART_SHIFT);
}
