import type { Marker, Project, Separation, Track } from "@musicallab/shared-types";
import { create } from "zustand";

import { audioEngine } from "../audio/engineInstance";
import { fetchAudio, fetchPeaks } from "../audio/projectFiles";
import type { LoopRegion } from "../audio/transport";
import { layerLevels } from "../features/separation/stems";
import { errorMessage } from "../lib/format";
import { api } from "../services/api";
import { useEngineStore } from "./engineStore";

export const MAX_ZOOM_LEVEL = 10;
const ZOOM_FACTOR = 1.6;

/** Pixels per second for a zoom level, where level 0 fits the whole song in the view. */
export function pixelsPerSecond(level: number, fitPps: number): number {
  return fitPps * ZOOM_FACTOR ** Math.min(Math.max(level, 0), MAX_ZOOM_LEVEL);
}

type Status = "empty" | "loading" | "ready" | "no-audio" | "error";
type StemsStatus = "none" | "loading" | "ready" | "error";
export type ListenMode = "original" | "stems";

interface StudioState {
  status: Status;
  loadingLabel: string | null;
  error: string | null;
  project: Project | null;
  track: Track | null;
  /** Interleaved [min, max] pairs for WaveSurfer (one channel). */
  peaks: Float32Array | null;
  markers: Marker[];
  selection: LoopRegion | null;
  loopOn: boolean;
  zoomLevel: number;
  /** Stems of the shown separation, loaded in the AudioEngine as extra layers. */
  separation: Separation | null;
  stemsStatus: StemsStatus;
  stemsError: string | null;
  stemPeaks: Record<string, Float32Array>;
  listen: ListenMode;
  stemOn: Record<string, boolean>;

  open: (projectId: string) => Promise<void>;
  /** Loads a separation's stems (null = newest of the project, if any). */
  loadStems: (separationId: string | null) => Promise<void>;
  clearStems: () => void;
  setListen: (mode: ListenMode) => void;
  toggleStem: (name: string) => void;
  soloStem: (name: string) => void;
  reset: () => void;
  setSelection: (selection: LoopRegion | null) => void;
  toggleLoop: () => void;
  syncLoopFromEngine: () => void;
  setZoom: (level: number) => void;
  addMarker: (time: number) => Promise<void>;
  updateMarker: (id: string, patch: { time_s?: number; label?: string }) => Promise<void>;
  removeMarker: (id: string) => Promise<void>;
}

let openGeneration = 0;
let stemsGeneration = 0;

const NO_STEMS = {
  separation: null,
  stemsStatus: "none" as StemsStatus,
  stemsError: null,
  stemPeaks: {},
  listen: "original" as ListenMode,
  stemOn: {},
};

export const useStudioStore = create<StudioState>((set, get) => {
  async function markerAction(action: () => Promise<unknown>) {
    const project = get().project;
    if (!project) return;
    try {
      await action();
      set({ markers: await api.listMarkers(project.id) });
    } catch (error) {
      set({ error: errorMessage(error) });
    }
  }

  function applyLevels() {
    const { separation, listen, stemOn } = get();
    const names = separation?.stems.map((s) => s.stem_name ?? "") ?? [];
    audioEngine.setLayerLevels(layerLevels(separation ? listen : "original", names, stemOn, separation?.output_gain ?? 1));
  }

  return {
    status: "empty",
    loadingLabel: null,
    error: null,
    project: null,
    track: null,
    peaks: null,
    markers: [],
    selection: null,
    loopOn: false,
    zoomLevel: 0,
    ...NO_STEMS,

    open: async (projectId) => {
      const generation = ++openGeneration;
      const stale = () => generation !== openGeneration;
      audioEngine.unload();
      set({
        status: "loading",
        loadingLabel: "Abrindo projeto",
        error: null,
        project: null,
        track: null,
        peaks: null,
        markers: [],
        selection: null,
        loopOn: false,
        zoomLevel: 0,
        ...NO_STEMS,
      });
      stemsGeneration += 1;
      try {
        const dataDir = useEngineStore.getState().status?.data_dir;
        if (!dataDir) throw new Error("Motor indisponível: pasta de dados desconhecida.");
        const [project, tracks, markers] = await Promise.all([
          api.openProject(projectId),
          api.listTracks(projectId),
          api.listMarkers(projectId),
        ]);
        if (stale()) return;
        const track = tracks.find((t) => t.kind === "original") ?? null;
        if (!track) {
          set({ status: "no-audio", project, markers, loadingLabel: null });
          return;
        }
        set({ project, track, markers, loadingLabel: "Lendo forma de onda" });
        const peaks = await fetchPeaks(dataDir, track);
        if (stale()) return;
        set({ peaks: Float32Array.from(peaks.data), loadingLabel: "Decodificando áudio" });
        const encoded = await fetchAudio(dataDir, track);
        if (stale()) return;
        await audioEngine.load(encoded);
        if (stale()) return;
        set({ status: "ready", loadingLabel: null });
        void get().loadStems(null);
      } catch (error) {
        if (!stale()) set({ status: "error", error: errorMessage(error), loadingLabel: null });
      }
    },

    reset: () => {
      openGeneration += 1;
      audioEngine.unload();
      stemsGeneration += 1;
      set({ status: "empty", project: null, track: null, peaks: null, markers: [], selection: null, loopOn: false, ...NO_STEMS });
    },

    loadStems: async (separationId) => {
      const project = get().project;
      if (!project || !audioEngine.loaded) return;
      const generation = ++stemsGeneration;
      const stale = () => generation !== stemsGeneration || get().project?.id !== project.id;
      try {
        const dataDir = useEngineStore.getState().status?.data_dir;
        if (!dataDir) throw new Error("Motor indisponível: pasta de dados desconhecida.");
        const list = await api.listSeparations(project.id);
        if (stale()) return;
        const separation = (separationId ? list.find((s) => s.id === separationId) : list[0]) ?? null;
        if (!separation) {
          audioEngine.unloadStems();
          set({ ...NO_STEMS });
          applyLevels();
          return;
        }
        set({ stemsStatus: "loading", stemsError: null });
        const stems = separation.stems.filter((s) => s.stem_name);
        const [audio, peaks] = await Promise.all([
          Promise.all(stems.map(async (s) => ({ name: s.stem_name as string, encoded: await fetchAudio(dataDir, s) }))),
          Promise.all(stems.map(async (s) => [s.stem_name as string, Float32Array.from((await fetchPeaks(dataDir, s)).data)] as const)),
        ]);
        if (stale()) return;
        await audioEngine.loadStems(audio);
        if (stale()) return;
        set({
          separation,
          stemsStatus: "ready",
          stemPeaks: Object.fromEntries(peaks),
          stemOn: Object.fromEntries(stems.map((s) => [s.stem_name as string, true])),
          listen: "stems",
        });
        applyLevels();
      } catch (error) {
        if (!stale()) set({ stemsStatus: "error", stemsError: errorMessage(error) });
      }
    },

    clearStems: () => {
      stemsGeneration += 1;
      audioEngine.unloadStems();
      set({ ...NO_STEMS });
      applyLevels();
    },

    setListen: (mode) => {
      set({ listen: mode });
      applyLevels();
    },

    toggleStem: (name) => {
      set((s) => ({ stemOn: { ...s.stemOn, [name]: s.stemOn[name] === false }, listen: "stems" }));
      applyLevels();
    },

    soloStem: (name) => {
      const { separation, stemOn, listen } = get();
      if (!separation) return;
      const names = separation.stems.map((s) => s.stem_name ?? "");
      const alreadySolo = listen === "stems" && names.every((n) => (n === name) === (stemOn[n] !== false));
      // Solo again on the soloed stem turns every stem back on.
      set({ stemOn: Object.fromEntries(names.map((n) => [n, alreadySolo || n === name])), listen: "stems" });
      applyLevels();
    },

    setSelection: (selection) => {
      set({ selection });
      if (selection === null) {
        if (get().loopOn) audioEngine.setLoop(null);
        set({ loopOn: false });
      } else if (get().loopOn) {
        audioEngine.setLoop(selection);
      }
    },

    toggleLoop: () => {
      const { selection, loopOn } = get();
      if (!selection) return;
      audioEngine.setLoop(loopOn ? null : selection);
      set({ loopOn: audioEngine.loop !== null });
    },

    syncLoopFromEngine: () => set({ loopOn: audioEngine.loop !== null }),

    setZoom: (level) => set({ zoomLevel: Math.min(Math.max(Math.round(level), 0), MAX_ZOOM_LEVEL) }),

    addMarker: (time) =>
      markerAction(() => api.createMarker(get().project?.id ?? "", Math.max(0, Math.round(time * 1000) / 1000))),
    updateMarker: (id, patch) => markerAction(() => api.updateMarker(id, patch)),
    removeMarker: (id) => markerAction(() => api.deleteMarker(id)),
  };
});
