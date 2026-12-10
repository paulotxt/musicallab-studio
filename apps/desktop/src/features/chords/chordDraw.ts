// Drawing of the chord strip under the beat strip (Phase 06): a band of sections (letters) and a
// row of chord blocks with their names, on the same time axis as the waveform (waveView).

import type { ChordAnalysis } from "@musicallab/shared-types";

import { timeAtX, xAtTime } from "../studio/laneDraw";
import type { WaveViewState } from "../studio/waveView";
import { chordSymbol, spellingAt } from "./chordNames";
import { indexAt } from "./chordNav";

export const SECTION_BAND = 12;
/** Chords below this confidence are drawn faded. */
export const LOW_CONFIDENCE = 0.5;

const SECTION_COLORS = [
  "124, 108, 242", "56, 189, 148", "236, 160, 64", "232, 92, 120", "80, 160, 230", "190, 120, 220", "150, 170, 80", "200, 140, 100",
];

export function sectionColor(label: string): string {
  const index = label.charCodeAt(0) - 65;
  return SECTION_COLORS[((index % SECTION_COLORS.length) + SECTION_COLORS.length) % SECTION_COLORS.length]!;
}

export interface ChordScene {
  view: WaveViewState;
  analysis: ChordAnalysis;
  /** Semitones applied to the names. */
  shift: number;
  position: number;
}

export type StripTarget = { kind: "section"; index: number } | { kind: "chord"; index: number } | null;

/** What a click at (x, y) CSS pixels hits. */
export function hitTest(view: WaveViewState, analysis: ChordAnalysis, x: number, y: number): StripTarget {
  const time = timeAtX(view, x);
  if (y < SECTION_BAND) {
    const i = indexAt(analysis.sections, time);
    return i >= 0 ? { kind: "section", index: i } : null;
  }
  const i = indexAt(analysis.chords, time);
  return i >= 0 ? { kind: "chord", index: i } : null;
}

export function drawChords(g: CanvasRenderingContext2D, width: number, height: number, ratio: number, s: ChordScene): void {
  g.clearRect(0, 0, width, height);
  const cssWidth = width / ratio;
  const t0 = timeAtX(s.view, 0);
  const t1 = timeAtX(s.view, cssWidth);
  const band = SECTION_BAND * ratio;
  g.textBaseline = "middle";

  g.font = `600 ${9 * ratio}px ui-sans-serif, system-ui, sans-serif`;
  for (const section of s.analysis.sections) {
    if (section.end < t0 || section.start > t1) continue;
    const x0 = Math.max(0, xAtTime(s.view, section.start) * ratio);
    const x1 = Math.min(width, xAtTime(s.view, section.end) * ratio);
    const color = sectionColor(section.label);
    g.fillStyle = `rgba(${color}, 0.35)`;
    g.fillRect(x0, 0, Math.max(1, x1 - x0 - ratio), band - ratio);
    if (x1 - x0 > 14 * ratio) {
      g.fillStyle = `rgba(${color}, 1)`;
      g.fillText(section.label, x0 + 3 * ratio, band / 2);
    }
  }

  const current = indexAt(s.analysis.chords, s.position);
  g.font = `600 ${11 * ratio}px ui-sans-serif, system-ui, sans-serif`;
  s.analysis.chords.forEach((chord, i) => {
    if (chord.end < t0 || chord.start > t1) return;
    const name = chordSymbol(chord.label, s.shift, spellingAt(s.analysis.keys, chord.start, s.shift));
    if (!name) return;
    const x0 = Math.max(0, xAtTime(s.view, chord.start) * ratio);
    const x1 = Math.min(width, xAtTime(s.view, chord.end) * ratio);
    const low = chord.confidence < LOW_CONFIDENCE;
    g.fillStyle = i === current ? "rgba(124, 108, 242, 0.55)" : low ? "rgba(63, 63, 70, 0.35)" : "rgba(63, 63, 70, 0.7)";
    g.fillRect(x0, band, Math.max(1, x1 - x0 - ratio), height - band);
    const textWidth = g.measureText(name).width;
    if (x1 - x0 >= textWidth + 6 * ratio) {
      g.fillStyle = low ? "rgba(244, 244, 245, 0.5)" : "rgba(244, 244, 245, 0.95)";
      g.fillText(name, x0 + 3 * ratio, band + (height - band) / 2);
    }
  });

  const playX = xAtTime(s.view, s.position) * ratio;
  if (playX >= 0 && playX <= width) {
    g.fillStyle = "rgba(244, 244, 245, 0.9)";
    g.fillRect(playX, 0, ratio, height);
  }
}
