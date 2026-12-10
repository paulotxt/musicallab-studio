// Export of the open project (ADR-022): the mix or the stems, at the speed and pitch the user
// hears, rendered by the engine; the files are then copied where the user chooses through the
// native dialog (Rust command save_export_files).

import type { ExportFormat, ExportKind, ExportLayer, ExportResult, Job } from "@musicallab/shared-types";
import { invoke } from "@tauri-apps/api/core";
import { create } from "zustand";

import { audioEngine } from "../audio/engineInstance";
import { type BitDepth, buildExportRequest, type ExportRange, type PlaybackSnapshot } from "../features/export/exportPlan";
import { stemLabel } from "../features/separation/stems";
import { errorMessage } from "../lib/format";
import { api } from "../services/api";
import { isActive, pollJob } from "./separationStore";
import { useStudioStore } from "./studioStore";

type Status = "idle" | "exporting" | "saving";

interface ExportState {
  projectId: string | null;
  kind: ExportKind;
  format: ExportFormat;
  bitDepth: BitDepth;
  range: ExportRange;
  /** Stem names left out of a stems export (everything else is exported). */
  excludedStems: string[];
  status: Status;
  job: Job | null;
  result: ExportResult | null;
  error: string | null;
  /** Where the last result was saved (file or folder). */
  savedTo: string | null;

  reset: (projectId: string | null) => void;
  setKind: (kind: ExportKind) => void;
  setFormat: (format: ExportFormat) => void;
  setBitDepth: (bitDepth: BitDepth) => void;
  setRange: (range: ExportRange) => void;
  toggleStem: (name: string) => void;
  start: () => Promise<void>;
  cancel: () => Promise<void>;
  save: () => Promise<void>;
  dismissError: () => void;
}

/** What plays now: the AudioEngine's layers with the gain and pan they really have. */
export function playbackSnapshot(): PlaybackSnapshot {
  const { track, separation } = useStudioStore.getState();
  const layers: ExportLayer[] = [];
  for (const name of audioEngine.layerNames) {
    const trackId = name === "original" ? track?.id : separation?.stems.find((s) => s.stem_name === name)?.id;
    if (!trackId) continue;
    layers.push({
      track_id: trackId,
      name,
      label: name === "original" ? "Original" : stemLabel(name),
      gain: audioEngine.layerLevel(name) ?? 0,
      pan: audioEngine.layerPan(name) ?? 0,
    });
  }
  return {
    layers,
    rate: audioEngine.rate,
    semitones: audioEngine.semitones,
    sampleRate: audioEngine.sampleRate ?? 48000,
    loop: audioEngine.loop,
  };
}

let generation = 0;

export const useExportStore = create<ExportState>((set, get) => ({
  projectId: null,
  kind: "mix",
  format: "wav",
  bitDepth: 24,
  range: "song",
  excludedStems: [],
  status: "idle",
  job: null,
  result: null,
  error: null,
  savedTo: null,

  reset: (projectId) => {
    if (projectId === get().projectId) return;
    generation++;
    set({ projectId, status: "idle", job: null, result: null, error: null, savedTo: null, excludedStems: [], range: "song" });
  },
  setKind: (kind) => set({ kind }),
  setFormat: (format) => set({ format }),
  setBitDepth: (bitDepth) => set({ bitDepth }),
  setRange: (range) => set({ range }),
  toggleStem: (name) => {
    const excluded = get().excludedStems;
    set({ excludedStems: excluded.includes(name) ? excluded.filter((n) => n !== name) : [...excluded, name] });
  },

  start: async () => {
    const { projectId, status, kind, format, bitDepth, range, excludedStems } = get();
    if (!projectId || status !== "idle") return;
    const snapshot = playbackSnapshot();
    const stems = snapshot.layers.map((l) => l.name).filter((n) => n !== "original" && !excludedStems.includes(n));
    const built = buildExportRequest({ kind, format, bitDepth, range, stems }, snapshot);
    if ("error" in built) {
      set({ error: built.error });
      return;
    }
    const gen = ++generation;
    set({ status: "exporting", error: null, result: null, savedTo: null, job: null });
    try {
      const job = await api.startExport(projectId, built.request);
      if (gen !== generation) return;
      set({ job });
      const done = await pollJob(job, (j) => gen === generation && set({ job: j }));
      if (gen !== generation) return;
      if (done.status === "failed") throw new Error(done.error_message ?? "A exportação falhou.");
      if (done.status !== "completed") return;
      const result = await api.getExport(projectId, done.id);
      if (gen === generation) set({ result });
    } catch (error) {
      if (gen === generation) set({ error: errorMessage(error) });
    } finally {
      if (gen === generation) set({ status: "idle", job: null });
    }
  },

  cancel: async () => {
    const job = get().job;
    if (!isActive(job)) return;
    try {
      await api.cancelJob(job.id);
    } catch (error) {
      set({ error: errorMessage(error) });
    }
  },

  save: async () => {
    const result = get().result;
    if (!result || get().status !== "idle") return;
    set({ status: "saving", error: null });
    try {
      const saved = await invoke<string | null>("save_export_files", { files: result.files.map((f) => f.relative_path) });
      if (saved) set({ savedTo: saved });
    } catch (error) {
      set({ error: errorMessage(error) });
    } finally {
      set({ status: "idle" });
    }
  },

  dismissError: () => set({ error: null }),
}));
