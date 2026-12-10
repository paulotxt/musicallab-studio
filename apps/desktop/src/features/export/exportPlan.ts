// Export (ADR-022): what the user chose plus a snapshot of what plays now -> the engine request.
// Pure functions; the store reads the snapshot from the AudioEngine (the gains and pans it really
// uses, so the export cannot drift from what is heard).

import type { ExportFormat, ExportKind, ExportLayer, ExportRequest } from "@musicallab/shared-types";

import type { LoopRegion } from "../../audio/transport";

export type ExportRange = "song" | "loop";
export type BitDepth = 16 | 24;

export interface FormatOption {
  id: ExportFormat;
  label: string;
  hint: string;
  lossless: boolean;
}

export const FORMATS: FormatOption[] = [
  { id: "wav", label: "WAV", hint: "sem perda, para DAW", lossless: true },
  { id: "flac", label: "FLAC", hint: "sem perda, ~50% menor", lossless: true },
  { id: "mp3", label: "MP3 320 kbit/s", hint: "celular, compartilhar", lossless: false },
  { id: "m4a", label: "M4A (AAC 256 kbit/s)", hint: "Apple, compartilhar", lossless: false },
];

export function isLossless(format: ExportFormat): boolean {
  return FORMATS.find((f) => f.id === format)?.lossless ?? false;
}

export interface ExportChoice {
  kind: ExportKind;
  format: ExportFormat;
  bitDepth: BitDepth;
  range: ExportRange;
  /** kind "stems": the stem layer names to write. */
  stems: string[];
}

export interface PlaybackSnapshot {
  /** AudioEngine layers in playback order (original first), with the gain and pan they play at. */
  layers: ExportLayer[];
  rate: number;
  semitones: number;
  sampleRate: number;
  loop: LoopRegion | null;
}

export type BuildResult = { request: ExportRequest } | { error: string };

export function buildExportRequest(choice: ExportChoice, snapshot: PlaybackSnapshot): BuildResult {
  const { layers } = snapshot;
  if (layers.length === 0 || layers[0]!.name !== "original") return { error: "Abra uma música antes de exportar." };
  const stemIds = layers.filter((l) => l.name !== "original" && choice.stems.includes(l.name)).map((l) => l.track_id);
  if (choice.kind === "stems" && stemIds.length === 0) return { error: "Escolha pelo menos um stem." };
  if (choice.kind === "mix" && !layers.some((l) => l.gain > 0)) {
    return { error: "Nada audível na mixagem: todos os canais estão mudos." };
  }
  if (choice.range === "loop" && !snapshot.loop) return { error: "Não há loop ativo." };
  const loop = choice.range === "loop" ? snapshot.loop : null;
  return {
    request: {
      kind: choice.kind,
      format: choice.format,
      bit_depth: choice.bitDepth,
      sample_rate: snapshot.sampleRate,
      rate: snapshot.rate,
      semitones: snapshot.semitones,
      start_s: loop ? loop.start : 0,
      end_s: loop ? loop.end : null,
      layers,
      stem_ids: choice.kind === "stems" ? stemIds : [],
    },
  };
}

/** "0,75× · +2 st", or null at the original speed and pitch. */
export function tempoSummary(rate: number, semitones: number): string | null {
  const parts: string[] = [];
  if (rate !== 1) parts.push(`${rate.toFixed(2).replace(".", ",")}×`);
  if (semitones !== 0) parts.push(`${semitones > 0 ? "+" : "−"}${Math.abs(semitones)} st`);
  return parts.length ? parts.join(" · ") : null;
}

/** "−0,4 dBFS" for a peak; clipping is reported separately. */
export function formatPeak(dbfs: number | null): string {
  if (dbfs === null) return "silêncio";
  const rounded = Math.round(dbfs * 10) / 10;
  return `${rounded > 0 ? "+" : rounded < 0 ? "−" : ""}${Math.abs(rounded).toFixed(1).replace(".", ",")} dBFS`;
}
