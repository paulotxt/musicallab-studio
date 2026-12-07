// The main waveform's horizontal view (scroll and zoom), shared so the stem lanes draw the exact
// same time window under it. WaveSurfer owns the scroll; lanes only read it.

import type WaveSurfer from "wavesurfer.js";

let current: { ws: WaveSurfer; pxPerSec: number } | null = null;

export interface WaveViewState {
  /** Pixels scrolled from the start of the song. */
  scrollPx: number;
  pxPerSec: number;
}

export function setWaveView(ws: WaveSurfer, pxPerSec: number): void {
  current = { ws, pxPerSec };
}

export function clearWaveView(ws: WaveSurfer): void {
  if (current?.ws === ws) current = null;
}

export function waveView(): WaveViewState | null {
  if (!current || !(current.pxPerSec > 0)) return null;
  return { scrollPx: current.ws.getScroll(), pxPerSec: current.pxPerSec };
}
