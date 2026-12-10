// Chords, key and structure of the open project (Phase 06): detection (downloads the lv-chordia
// model on first use), transposition of the chart and its export as text.

import type { AiModel, ChordAnalysis, Job } from "@musicallab/shared-types";
import { invoke } from "@tauri-apps/api/core";
import { create } from "zustand";

import { audioEngine } from "../audio/engineInstance";
import { buildChart, chartFileName } from "../features/chords/chordChart";
import { clampChartShift } from "../features/chords/chordNames";
import { errorMessage } from "../lib/format";
import { api } from "../services/api";
import { useBeatsStore } from "./beatsStore";
import { isActive, pollJob, useSeparationStore } from "./separationStore";
import { useStudioStore } from "./studioStore";

type Status = "idle" | "loading" | "downloading" | "analyzing" | "exporting";

interface ChordsState {
  projectId: string | null;
  analysis: ChordAnalysis | null;
  status: Status;
  job: Job | null;
  error: string | null;
  /** Chord names follow the pitch control (the chords you hear). */
  followPitch: boolean;
  /** Extra chart-only transposition, like a capo (−11…+11). */
  chartShift: number;
  /** Where the last export was saved. */
  exportedTo: string | null;

  load: (projectId: string) => Promise<void>;
  clear: () => void;
  detect: () => Promise<void>;
  setFollowPitch: (on: boolean) => void;
  setChartShift: (semitones: number) => void;
  /** The chart as it would be exported now (needs chords and a beat grid), with its file name. */
  chartText: () => { text: string; name: string } | null;
  exportChart: () => Promise<void>;
  dismissError: () => void;
}

/** The installed or recommended chord model. */
export function chordModel(models: AiModel[]): AiModel | null {
  const list = models.filter((m) => m.kind === "chords");
  return list.find((m) => m.installed) ?? list.find((m) => m.recommended) ?? list[0] ?? null;
}

/** Semitones applied to the chord names now: pitch control (if followed) + chart adjustment. */
export function displayShift(state: Pick<ChordsState, "followPitch" | "chartShift">, pitchSemitones: number): number {
  return (state.followPitch ? pitchSemitones : 0) + state.chartShift;
}

let generation = 0;

export const useChordsStore = create<ChordsState>((set, get) => ({
  projectId: null,
  analysis: null,
  status: "idle",
  job: null,
  error: null,
  followPitch: true,
  chartShift: 0,
  exportedTo: null,

  load: async (projectId) => {
    const gen = ++generation;
    set({ projectId, analysis: null, status: "loading", job: null, error: null, chartShift: 0, exportedTo: null });
    try {
      const analysis = await api.getChords(projectId);
      if (gen === generation) set({ analysis });
    } catch (error) {
      if (gen === generation) set({ error: errorMessage(error) });
    } finally {
      if (gen === generation) set({ status: "idle" });
    }
  },

  clear: () => {
    generation++;
    set({ projectId: null, analysis: null, status: "idle", job: null, error: null, chartShift: 0, exportedTo: null });
  },

  detect: async () => {
    const projectId = get().projectId;
    if (!projectId || get().status !== "idle") return;
    const gen = generation;
    set({ error: null });
    try {
      const separation = useSeparationStore.getState();
      if (separation.models.length === 0) await separation.loadModels();
      let model = chordModel(useSeparationStore.getState().models);
      if (!model) throw new Error("Nenhum modelo de acordes no catálogo.");
      if (!model.installed) {
        set({ status: "downloading" });
        await useSeparationStore.getState().download(model.id);
        model = chordModel(useSeparationStore.getState().models);
        if (!model?.installed) throw new Error(useSeparationStore.getState().modelsError ?? "O download do modelo não terminou.");
      }
      if (gen !== generation) return;
      set({ status: "analyzing", job: null });
      const result = await api.analyzeChords(projectId, model.id);
      if (result.job) {
        set({ job: result.job });
        const done = await pollJob(result.job, (job) => gen === generation && set({ job }));
        if (gen !== generation) return;
        if (done.status === "failed") throw new Error(done.error_message ?? "A análise falhou.");
        if (done.status !== "completed") return;
        const analysis = await api.getChords(projectId);
        if (gen === generation) set({ analysis });
      } else if (gen === generation) {
        set({ analysis: result.chords });
      }
    } catch (error) {
      if (gen === generation) set({ error: errorMessage(error) });
    } finally {
      if (gen === generation) set({ status: "idle", job: null });
    }
  },

  setFollowPitch: (on) => set({ followPitch: on }),
  setChartShift: (semitones) => set({ chartShift: clampChartShift(semitones) }),

  chartText: () => {
    const { analysis, followPitch, chartShift } = get();
    const beats = useBeatsStore.getState().beats;
    if (!analysis || !beats) return null;
    const title = useStudioStore.getState().project?.name ?? "Música";
    const pitchShift = followPitch ? audioEngine.semitones : 0;
    const text = buildChart({
      title, chords: analysis.chords, key: analysis.key, keys: analysis.keys, sections: analysis.sections,
      downbeats: beats.downbeats, beatsPerBar: beats.beats_per_bar, bpm: beats.bpm, duration: audioEngine.duration,
      pitchShift, chartShift,
    });
    return { text, name: chartFileName(title, pitchShift + chartShift, analysis.key) };
  },

  exportChart: async () => {
    if (get().status !== "idle") return;
    const chart = get().chartText();
    if (!chart) return;
    set({ status: "exporting", error: null, exportedTo: null });
    try {
      const saved = await invoke<string | null>("save_text_file", { suggestedName: chart.name, contents: chart.text });
      set({ exportedTo: saved });
    } catch (error) {
      set({ error: errorMessage(error) });
    } finally {
      set({ status: "idle" });
    }
  },

  dismissError: () => set({ error: null }),
}));

export function detectingChords(state: Pick<ChordsState, "status" | "job">): boolean {
  return state.status === "downloading" || state.status === "analyzing" || isActive(state.job);
}
