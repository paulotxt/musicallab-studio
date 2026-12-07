// Mixer math (Phase 04). Pure functions: every gain the AudioEngine receives comes from here.

import type { Track } from "@musicallab/shared-types";

/** Fader bottom: silence (−∞). Mirrors MIX_MIN_DB in the engine's database model. */
export const MIN_DB = -60;
/** Channel fader top. */
export const MAX_DB = 6;
/** The master fader is the app volume (0–1 linear), so it tops out at unity. */
export const MASTER_MAX_DB = 0;
export const FADER_STEP_DB = 0.5;

export interface ChannelMix {
  /** Fader, relative to the channel's level in the original song. */
  gainDb: number;
  /** −1 (left) … 1 (right). */
  pan: number;
  muted: boolean;
  soloed: boolean;
}

export const NEUTRAL_MIX: ChannelMix = { gainDb: 0, pan: 0, muted: false, soloed: false };

export type ListenMode = "original" | "stems";

const clamp = (v: number, lo: number, hi: number) => Math.min(Math.max(v, lo), hi);

export function dbToGain(db: number): number {
  return !Number.isFinite(db) || db <= MIN_DB ? 0 : 10 ** (db / 20);
}

export function gainToDb(gain: number, maxDb = MAX_DB): number {
  return gain > 0 ? clamp(20 * Math.log10(gain), MIN_DB, maxDb) : MIN_DB;
}

/** Fader value snapped to the fader grid and range. */
export function snapDb(db: number, maxDb = MAX_DB): number {
  if (!Number.isFinite(db)) return MIN_DB;
  return clamp(Math.round(db / FADER_STEP_DB) * FADER_STEP_DB, MIN_DB, maxDb);
}

export function formatDb(db: number): string {
  if (db <= MIN_DB) return "−∞";
  const rounded = Math.round(db * 10) / 10;
  if (rounded === 0) return "0.0";
  return `${rounded > 0 ? "+" : "−"}${Math.abs(rounded).toFixed(1)}`;
}

export function formatPan(pan: number): string {
  const percent = Math.round(pan * 100);
  if (percent === 0) return "C";
  return `${percent < 0 ? "L" : "R"}${Math.abs(percent)}`;
}

export function mixFromTrack(track: Pick<Track, "gain_db" | "pan" | "muted" | "soloed">): ChannelMix {
  return {
    gainDb: snapDb(track.gain_db ?? 0),
    pan: clamp(track.pan ?? 0, -1, 1),
    muted: Boolean(track.muted),
    soloed: Boolean(track.soloed),
  };
}

/**
 * Whether a channel is heard. Solo-in-place with several solos allowed: while any channel is
 * soloed only the soloed ones play. Mute always wins, also over solo.
 */
export function isAudible(name: string, channels: Record<string, ChannelMix>): boolean {
  const channel = channels[name] ?? NEUTRAL_MIX;
  if (channel.muted) return false;
  const anySolo = Object.values(channels).some((c) => c.soloed);
  return !anySolo || channel.soloed;
}

/**
 * Gain per AudioEngine layer. "original": only the song at unity. "stems": each audible stem at
 * its fader, multiplied by 1/outputGain to undo the anti-clipping scale applied to the stem files
 * (so 0 dB on every stem sums back to the original).
 */
export function layerGains(
  mode: ListenMode,
  stems: string[],
  channels: Record<string, ChannelMix>,
  outputGain: number,
): Record<string, number> {
  const compensation = outputGain > 0 ? 1 / outputGain : 1;
  const gains: Record<string, number> = { original: mode === "original" ? 1 : 0 };
  for (const stem of stems) {
    gains[stem] =
      mode === "stems" && isAudible(stem, channels) ? dbToGain((channels[stem] ?? NEUTRAL_MIX).gainDb) * compensation : 0;
  }
  return gains;
}

/** Pan per stem layer (the original is always centred). */
export function layerPans(stems: string[], channels: Record<string, ChannelMix>): Record<string, number> {
  const pans: Record<string, number> = { original: 0 };
  for (const stem of stems) pans[stem] = channels[stem]?.pan ?? 0;
  return pans;
}

/** The fields of a channel that differ from `before`, in the API's names. */
export function mixPatch(before: ChannelMix, after: ChannelMix) {
  const patch: { gain_db?: number; pan?: number; muted?: boolean; soloed?: boolean } = {};
  if (before.gainDb !== after.gainDb) patch.gain_db = after.gainDb;
  if (before.pan !== after.pan) patch.pan = after.pan;
  if (before.muted !== after.muted) patch.muted = after.muted;
  if (before.soloed !== after.soloed) patch.soloed = after.soloed;
  return patch;
}
