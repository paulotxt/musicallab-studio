// Pure transport math (no Web Audio): position from an audio-clock anchor, loop wrapping and
// clamping. AudioEngine owns the real clock (AudioContext.currentTime); tests use a fake one.

export interface LoopRegion {
  start: number;
  end: number;
}

export interface TransportState {
  duration: number;
  playing: boolean;
  /** Song position (s) at `anchorClock`. When paused, the position itself. */
  anchorPosition: number;
  /**
   * Audio-clock time (s) when playback (re)started from `anchorPosition`, or when the last speed
   * change takes effect. It can lie slightly in the future: a change scheduled ahead (Phase 05).
   */
  anchorClock: number;
  /** Song seconds per audio-clock second from `anchorClock` on (1 = normal speed). */
  rate: number;
  /** Song seconds per clock second before `anchorClock` (the previous speed; 0 = not yet started). */
  leadRate: number;
  loop: LoopRegion | null;
}

/** Loops shorter than this are rejected: they would retrigger the source too fast to hear. */
export const MIN_LOOP_SECONDS = 0.05;

export function initialState(duration: number): TransportState {
  return { duration, playing: false, anchorPosition: 0, anchorClock: 0, rate: 1, leadRate: 0, loop: null };
}

export function clampTime(time: number, duration: number): number {
  if (!Number.isFinite(time)) return 0;
  return Math.min(Math.max(time, 0), Math.max(duration, 0));
}

export function normalizeLoop(loop: LoopRegion | null, duration: number): LoopRegion | null {
  if (loop === null) return null;
  const start = clampTime(Math.min(loop.start, loop.end), duration);
  const end = clampTime(Math.max(loop.start, loop.end), duration);
  return end - start >= MIN_LOOP_SECONDS ? { start, end } : null;
}

export function isInsideLoop(time: number, loop: LoopRegion): boolean {
  return time >= loop.start && time < loop.end;
}

/**
 * Position at audio-clock time `clock`. While looping, playback started inside the region wraps
 * from `end` back to `start` exactly like AudioBufferSourceNode.loop does.
 */
export function positionAt(state: TransportState, clock: number): number {
  if (!state.playing) return state.anchorPosition;
  const elapsed = clock - state.anchorClock;
  if (elapsed < 0) return Math.max(0, state.anchorPosition + elapsed * state.leadRate);
  const raw = state.anchorPosition + elapsed * state.rate;
  const { loop } = state;
  if (loop && state.anchorPosition < loop.end && raw >= loop.end) {
    const length = loop.end - loop.start;
    return loop.start + ((raw - loop.end) % length);
  }
  return Math.min(raw, state.duration);
}

/** True once a non-looping playback has reached the end of the song. */
export function reachedEnd(state: TransportState, clock: number): boolean {
  return state.playing && state.loop === null && positionAt(state, clock) >= state.duration;
}

export function formatClock(seconds: number): string {
  const safe = Number.isFinite(seconds) && seconds > 0 ? seconds : 0;
  const minutes = Math.floor(safe / 60);
  const rest = safe - minutes * 60;
  return `${minutes}:${rest.toFixed(1).padStart(4, "0")}`;
}
