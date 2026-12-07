import type { Marker, Project, Track } from "@musicallab/shared-types";
import { create } from "zustand";

import { audioEngine } from "../audio/engineInstance";
import { fetchAudio, fetchPeaks } from "../audio/projectFiles";
import type { LoopRegion } from "../audio/transport";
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

  open: (projectId: string) => Promise<void>;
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
      });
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
      } catch (error) {
        if (!stale()) set({ status: "error", error: errorMessage(error), loadingLabel: null });
      }
    },

    reset: () => {
      openGeneration += 1;
      audioEngine.unload();
      set({ status: "empty", project: null, track: null, peaks: null, markers: [], selection: null, loopOn: false });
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
