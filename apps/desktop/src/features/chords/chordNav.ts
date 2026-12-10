// Navigation over the chord analysis (Phase 06): which chord/section sounds at a time, and where
// the previous/next one starts. Pure (testable); "N" (no chord) segments are skipped.

import type { ChordSegment, Section } from "@musicallab/shared-types";

/** Pressing "previous" within this many seconds after a start goes to the one before (like a CD player). */
export const RESTART_GRACE_S = 0.8;

/** Index of the segment containing `time` (start <= time < end), or -1. Binary search. */
export function indexAt(list: readonly { start: number; end: number }[], time: number): number {
  let lo = 0;
  let hi = list.length - 1;
  while (lo <= hi) {
    const mid = (lo + hi) >> 1;
    const item = list[mid]!;
    if (time < item.start) hi = mid - 1;
    else if (time >= item.end) lo = mid + 1;
    else return mid;
  }
  return -1;
}

const isChord = (c: ChordSegment) => c.label !== "N" && c.label !== "X";

/** The chord sounding at `time` (null in silence/no-chord) and the next real chord after it. */
export function currentAndNext(chords: readonly ChordSegment[], time: number): { current: ChordSegment | null; next: ChordSegment | null } {
  const i = indexAt(chords, time);
  const current = i >= 0 && isChord(chords[i]!) ? chords[i]! : null;
  let next: ChordSegment | null = null;
  const from = i >= 0 ? i + 1 : chords.findIndex((c) => c.start > time);
  if (from >= 0) {
    for (let j = from; j < chords.length; j++) {
      if (isChord(chords[j]!)) {
        next = chords[j]!;
        break;
      }
    }
  }
  return { current, next };
}

/** Start of the next (+1) or previous (−1) chord/section relative to `time`; null at the ends. */
export function stepTarget<T extends { start: number }>(
  list: readonly T[], time: number, direction: 1 | -1, keep: (item: T) => boolean = () => true,
): number | null {
  if (direction > 0) {
    const item = list.find((c) => c.start > time + 1e-3 && keep(c));
    return item ? item.start : null;
  }
  for (let j = list.length - 1; j >= 0; j--) {
    const item = list[j]!;
    if (keep(item) && item.start < time - RESTART_GRACE_S) return item.start;
  }
  return list.length > 0 ? 0 : null;
}

export function chordStep(chords: readonly ChordSegment[], time: number, direction: 1 | -1): number | null {
  return stepTarget(chords, time, direction, isChord);
}

export function sectionStep(sections: readonly Section[], time: number, direction: 1 | -1): number | null {
  return stepTarget(sections, time, direction);
}
