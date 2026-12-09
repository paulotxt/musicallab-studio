// Beat grid of the open project (Phase 05): detection (downloads the Beat This! model on first
// use), corrections, tap tempo, and the metronome/count-in settings.

import type { AiModel, Beats, Job } from "@musicallab/shared-types";
import { create } from "zustand";

import { audioEngine, metronome } from "../audio/engineInstance";
import { type Grid, gridFromTaps, tapBpm, tooDense } from "../features/tempo/gridEdit";
import { errorMessage } from "../lib/format";
import { api } from "../services/api";
import { isActive, pollJob, useSeparationStore } from "./separationStore";

type Status = "idle" | "loading" | "downloading" | "analyzing" | "saving";

/** Taps further apart than this (song seconds) start a new series. */
const TAP_RESET_S = 3;

interface BeatsState {
  projectId: string | null;
  beats: Beats | null;
  status: Status;
  job: Job | null;
  error: string | null;
  /** Song times of the current tap series. */
  taps: number[];
  metronomeOn: boolean;
  metronomeVolume: number;
  /** 0 = no count-in. */
  countInBars: number;

  load: (projectId: string) => Promise<void>;
  clear: () => void;
  detect: () => Promise<void>;
  edit: (change: (grid: Grid) => Grid) => Promise<void>;
  restore: () => Promise<void>;
  tap: () => void;
  applyTaps: () => Promise<void>;
  setMetronome: (on: boolean) => void;
  setMetronomeVolume: (volume: number) => void;
  setCountIn: (bars: number) => void;
  /** Play (with count-in if set) or pause: what Space and the play button do. */
  togglePlay: () => Promise<void>;
  dismissError: () => void;
}

export function gridOf(beats: Beats): Grid {
  return { beats: beats.beats, downbeats: beats.downbeats, beatsPerBar: beats.beats_per_bar };
}

/** The installed or recommended beat model. */
export function beatModel(models: AiModel[]): AiModel | null {
  const beatsModels = models.filter((m) => m.kind === "beats");
  return beatsModels.find((m) => m.installed) ?? beatsModels.find((m) => m.recommended) ?? beatsModels[0] ?? null;
}

let generation = 0;

export const useBeatsStore = create<BeatsState>((set, get) => {
  function show(beats: Beats | null) {
    set({ beats });
    metronome.setGrid(beats ? gridOf(beats) : null);
  }

  async function analyze(projectId: string, modelId: string, gen: number) {
    set({ status: "analyzing", job: null });
    const result = await api.analyzeBeats(projectId, modelId);
    if (result.job) {
      set({ job: result.job });
      const done = await pollJob(result.job, (job) => gen === generation && set({ job }));
      if (gen !== generation) return;
      if (done.status === "failed") throw new Error(done.error_message ?? "A análise falhou.");
      if (done.status !== "completed") return;
      show(await api.getBeats(projectId));
    } else if (gen === generation) {
      show(result.beats);
    }
  }

  return {
    projectId: null,
    beats: null,
    status: "idle",
    job: null,
    error: null,
    taps: [],
    metronomeOn: false,
    metronomeVolume: metronome.volume,
    countInBars: 0,

    load: async (projectId) => {
      const gen = ++generation;
      set({ projectId, beats: null, status: "loading", job: null, error: null, taps: [] });
      metronome.setGrid(null);
      try {
        const beats = await api.getBeats(projectId);
        if (gen === generation) show(beats);
      } catch (error) {
        if (gen === generation) set({ error: errorMessage(error) });
      } finally {
        if (gen === generation) set({ status: "idle" });
      }
    },

    clear: () => {
      generation++;
      set({ projectId: null, beats: null, status: "idle", job: null, error: null, taps: [] });
      metronome.setGrid(null);
    },

    detect: async () => {
      const projectId = get().projectId;
      if (!projectId || get().status !== "idle") return;
      const gen = generation;
      set({ error: null });
      try {
        const separation = useSeparationStore.getState();
        if (separation.models.length === 0) await separation.loadModels();
        let model = beatModel(useSeparationStore.getState().models);
        if (!model) throw new Error("Nenhum modelo de batidas no catálogo.");
        if (!model.installed) {
          set({ status: "downloading" });
          await useSeparationStore.getState().download(model.id);
          model = beatModel(useSeparationStore.getState().models);
          if (!model?.installed) throw new Error(useSeparationStore.getState().modelsError ?? "O download do modelo não terminou.");
        }
        if (gen !== generation) return;
        await analyze(projectId, model.id, gen);
      } catch (error) {
        if (gen === generation) set({ error: errorMessage(error) });
      } finally {
        if (gen === generation) set({ status: "idle", job: null });
      }
    },

    edit: async (change) => {
      const beats = get().beats;
      if (!beats || get().status !== "idle") return;
      const next = change(gridOf(beats));
      if (tooDense(next)) {
        set({ error: "Batidas próximas demais (mínimo 100 ms entre elas)." });
        return;
      }
      if (next.beats.length === 0) {
        set({ error: "A grade ficaria vazia." });
        return;
      }
      set({ status: "saving", error: null });
      try {
        show(await api.editBeats(beats.id, { beats: next.beats, downbeats: next.downbeats, beats_per_bar: next.beatsPerBar }));
      } catch (error) {
        set({ error: errorMessage(error) });
      } finally {
        set({ status: "idle" });
      }
    },

    restore: async () => {
      const beats = get().beats;
      if (!beats || get().status !== "idle") return;
      set({ status: "saving", error: null, taps: [] });
      try {
        show(await api.resetBeats(beats.id));
      } catch (error) {
        set({ error: errorMessage(error) });
      } finally {
        set({ status: "idle" });
      }
    },

    tap: () => {
      const now = audioEngine.position;
      const taps = get().taps;
      const last = taps.at(-1);
      set({ taps: last === undefined || now - last > TAP_RESET_S || now <= last ? [now] : [...taps, now].slice(-16) });
    },

    applyTaps: async () => {
      const { taps, beats } = get();
      const bpm = tapBpm(taps);
      if (bpm === null || !beats) return;
      const duration = audioEngine.duration;
      await get().edit((g) => gridFromTaps(taps, bpm, g.beatsPerBar, duration));
      set({ taps: [] });
    },

    setMetronome: (on) => {
      metronome.setEnabled(on);
      set({ metronomeOn: on });
    },

    setMetronomeVolume: (volume) => {
      metronome.setVolume(volume);
      set({ metronomeVolume: metronome.volume });
    },

    setCountIn: (bars) => set({ countInBars: Math.min(Math.max(Math.round(bars), 0), 2) }),

    togglePlay: async () => {
      if (audioEngine.playing) audioEngine.pause();
      else await metronome.play(get().beats ? get().countInBars : 0);
    },

    dismissError: () => set({ error: null }),
  };
});

export function detecting(state: Pick<BeatsState, "status" | "job">): boolean {
  return state.status === "downloading" || state.status === "analyzing" || isActive(state.job);
}
