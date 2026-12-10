// Chord chart as plain text, one cell per bar (Phase 06): the bars come from the beat grid in use
// (downbeats, possibly corrected by the user), the chords from the chord analysis, transposed and
// spelled like the screen shows them. Section letters and key changes start new lines.

import type { ChordSegment, KeyRegion, MusicalKey, Section } from "@musicallab/shared-types";

import { chordSymbol, formatShift, keyName, spellingAt } from "./chordNames";

export interface ChartInput {
  title: string;
  chords: ChordSegment[];
  key: MusicalKey | null;
  keys: KeyRegion[];
  sections: Section[];
  downbeats: number[];
  beatsPerBar: number;
  bpm: number | null;
  duration: number;
  /** Semitones from the pitch control (when chords follow it). */
  pitchShift: number;
  /** Semitones of the chart-only adjustment. */
  chartShift: number;
}

export interface Bar {
  start: number;
  end: number;
  /** Chord symbols in order, consecutive repeats merged; ["N.C."] when nothing sounds. */
  chords: string[];
}

const BARS_PER_LINE = 4;
const CELL = 12;
/** A chord counts in a bar when it sounds there for at least this share of a beat. */
const MIN_SHARE_OF_BEAT = 0.4;
const NO_CHORD = "N.C.";

export function formatTime(seconds: number): string {
  const s = Math.max(0, Math.round(seconds));
  return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`;
}

/** Bar edges from the downbeats: a pickup before the first downbeat (if > 0.3 s), then one bar per downbeat. */
export function barEdges(downbeats: number[], duration: number): [number, number][] {
  const edges: [number, number][] = [];
  const first = downbeats[0];
  if (first === undefined) return [[0, duration]];
  if (first > 0.3) edges.push([0, first]);
  downbeats.forEach((start, i) => {
    const end = downbeats[i + 1] ?? duration;
    if (end > start) edges.push([start, end]);
  });
  return edges;
}

export function bars(input: ChartInput): Bar[] {
  const shift = input.pitchShift + input.chartShift;
  const lengths = input.downbeats.slice(1).map((d, i) => d - input.downbeats[i]!).sort((a, b) => a - b);
  const typicalBar = lengths[Math.floor(lengths.length / 2)];
  const perBar = Math.max(1, input.beatsPerBar);
  return barEdges(input.downbeats, input.duration).map(([start, end]) => {
    // A pickup or the tail after the last downbeat is shorter than a bar: measure "a beat" by a
    // typical bar, so a chord that only starts in the last few ms of the pickup does not count.
    const full = typicalBar === undefined || (end - start > 0.75 * typicalBar && end - start < 1.25 * typicalBar);
    const beat = (full ? end - start : typicalBar) / perBar;
    const names: string[] = [];
    for (const chord of input.chords) {
      if (chord.end <= start || chord.start >= end) continue;
      const overlap = Math.min(chord.end, end) - Math.max(chord.start, start);
      if (overlap < MIN_SHARE_OF_BEAT * beat) continue;
      const name = chordSymbol(chord.label, shift, spellingAt(input.keys, Math.max(chord.start, start), shift));
      if (name && names.at(-1) !== name) names.push(name);
    }
    return { start, end, chords: names.length > 0 ? names : [NO_CHORD] };
  });
}

function cell(chords: string[]): string {
  const text = chords.join(" ");
  return ` ${text.padEnd(CELL)}`;
}

/** The bar whose start is nearest a time: where a section or key change opens a line. */
function barIndexAt(list: Bar[], time: number): number {
  let index = 0;
  list.forEach((bar, i) => {
    if (Math.abs(bar.start - time) < Math.abs(list[index]!.start - time)) index = i;
  });
  return index;
}

export function buildChart(input: ChartInput): string {
  const shift = input.pitchShift + input.chartShift;
  const list = bars(input);
  const lines: string[] = [input.title.trim() || "Música", ""];
  if (input.key) {
    const keyLine = `Tom: ${keyName(input.key, shift)}`;
    const others = input.keys.filter((k) => k.key !== input.key!.key);
    const modulations = others.length > 0 ? ` (também: ${[...new Set(others.map((k) => keyName(k, shift)))].join(", ")})` : "";
    lines.push(keyLine + modulations);
  }
  if (shift !== 0) {
    const parts = [];
    if (input.pitchShift !== 0) parts.push(`tom da reprodução ${formatShift(input.pitchShift)}`);
    if (input.chartShift !== 0) parts.push(`ajuste da cifra ${formatShift(input.chartShift)}`);
    const original = input.key ? ` (original: ${keyName(input.key, 0)})` : "";
    lines.push(`Transposição: ${formatShift(shift)} semitom(ns): ${parts.join(" + ")}${original}`);
  }
  const bpm = input.bpm === null ? "—" : String(Math.round(input.bpm));
  lines.push(`Andamento: ${bpm} BPM · ${input.beatsPerBar} tempos por compasso · ${list.length} compassos`);
  lines.push("Acordes reconhecidos automaticamente pelo MusicalLab Studio: confira de ouvido.");

  const sectionAt = new Map<number, Section>();
  for (const section of input.sections) sectionAt.set(barIndexAt(list, section.start), section);
  const keyChangeAt = new Map<number, KeyRegion>();
  input.keys.slice(1).forEach((region) => keyChangeAt.set(barIndexAt(list, region.start), region));

  let row: string[] = [];
  const flush = () => {
    if (row.length > 0) lines.push(`|${row.join("|")}|`);
    row = [];
  };
  list.forEach((bar, i) => {
    const section = sectionAt.get(i);
    const keyChange = keyChangeAt.get(i);
    if (section || keyChange || row.length === BARS_PER_LINE) flush();
    if (section) lines.push("", `[${section.label}] ${formatTime(bar.start)}`);
    if (keyChange) lines.push(`(Tom: ${keyName(keyChange, shift)})`);
    if (i === 0 && !section) lines.push("", formatTime(bar.start));
    row.push(cell(bar.chords));
  });
  flush();
  lines.push("");
  return lines.join("\r\n");
}

/** Safe default file name: the project name without characters Windows refuses. */
export function chartFileName(title: string, shift: number, key: MusicalKey | null): string {
  const base = title.replace(/[<>:"/\\|?*\u0000-\u001f]/g, "").replace(/[. ]+$/, "").trim().slice(0, 80) || "cifra";
  const suffix = key ? ` (${keyName(key, shift).replace(" maior", "").replace(" menor", "m")})` : "";
  return `${base}${suffix}.txt`;
}
