// Reads project files (audio copy, peaks) through Tauri's asset protocol. The protocol scope is
// limited to $APPLOCALDATA/projects/** (tauri.conf.json); nothing else on disk is reachable.

import type { PcmFile, PeaksFile, Track } from "@musicallab/shared-types";
import { convertFileSrc } from "@tauri-apps/api/core";

import { AssetPcmLayer, CHANNELS, type PcmLayerSource } from "./pcmSource";

/** Joins the engine data dir (absolute, OS separators) with a stored POSIX relative path. */
export function projectFilePath(dataDir: string, relativePath: string): string {
  if (relativePath.split("/").some((part) => part === ".." || part === "")) {
    throw new Error(`Invalid relative path: ${relativePath}`);
  }
  const windows = dataDir.includes("\\");
  const separator = windows ? "\\" : "/";
  const base = dataDir.replace(/[\\/]+$/, "");
  return [base, ...relativePath.split("/")].join(separator);
}

async function fetchAsset(dataDir: string, relativePath: string): Promise<Response> {
  const url = convertFileSrc(projectFilePath(dataDir, relativePath));
  const response = await fetch(url);
  if (!response.ok) throw new Error(`Não foi possível ler ${relativePath} (HTTP ${response.status})`);
  return response;
}

/**
 * A layer's playback PCM (ADR-019), read in blocks. Checks the engine decoded it at the rate the
 * AudioContext runs at: anything else would play at the wrong speed.
 */
export function pcmLayer(dataDir: string, pcm: PcmFile, sampleRate: number): PcmLayerSource {
  if (pcm.sample_rate !== sampleRate || pcm.channels !== CHANNELS || pcm.frames <= 0) {
    throw new Error("Áudio preparado em formato inesperado");
  }
  return new AssetPcmLayer(convertFileSrc(projectFilePath(dataDir, pcm.relative_path)), pcm.frames);
}

export function parsePeaks(value: unknown): PeaksFile {
  const file = value as Partial<PeaksFile> | null;
  if (
    !file ||
    file.version !== 1 ||
    typeof file.peaks_per_second !== "number" ||
    typeof file.length !== "number" ||
    !Array.isArray(file.data) ||
    file.data.length !== file.length * 2
  ) {
    throw new Error("Arquivo de forma de onda inválido");
  }
  return file as PeaksFile;
}

export async function fetchPeaks(dataDir: string, track: Track): Promise<PeaksFile> {
  if (!track.peaks_relative_path) throw new Error("A faixa não tem forma de onda calculada");
  return parsePeaks(await (await fetchAsset(dataDir, track.peaks_relative_path)).json());
}
