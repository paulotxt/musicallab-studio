import type { Marker, Project, Separation, Track } from "@musicallab/shared-types";
import { create } from "zustand";

import { audioEngine } from "../audio/engineInstance";
import { fetchPeaks, pcmLayer } from "../audio/projectFiles";
import type { LoopRegion } from "../audio/transport";
import {
  type ChannelMix,
  layerGains,
  layerPans,
  type ListenMode,
  mixFromTrack,
  mixPatch,
  NEUTRAL_MIX,
  snapDb,
} from "../features/mixer/mix";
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
export type { ListenMode };

/** Mixer edits are saved this long after the last change (a fader drag sends one request). */
const MIX_SAVE_DELAY_MS = 300;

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
  /** Mixer channel per stem name (Phase 04), saved on the stem's track. */
  mix: Record<string, ChannelMix>;

  open: (projectId: string) => Promise<void>;
  /** Loads a separation's stems (null = newest of the project, if any). */
  loadStems: (separationId: string | null) => Promise<void>;
  clearStems: () => void;
  setListen: (mode: ListenMode) => void;
  setChannelGain: (name: string, gainDb: number) => void;
  setChannelPan: (name: string, pan: number) => void;
  toggleMute: (name: string) => void;
  toggleSolo: (name: string) => void;
  resetChannel: (name: string) => void;
  resetMix: () => Promise<void>;
  /** Sends pending mixer edits now (before closing or switching projects). */
  flushMix: () => Promise<void>;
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
  mix: {} as Record<string, ChannelMix>,
};

// Pending mixer edits per track id. Track ids are unique, so a flush after switching projects
// still lands on the right rows.
const pendingMix = new Map<string, ReturnType<typeof mixPatch>>();
let mixTimer: ReturnType<typeof setTimeout> | null = null;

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
    const { separation, listen, mix } = get();
    const names = separation?.stems.map((s) => s.stem_name ?? "") ?? [];
    audioEngine.setLayerLevels(layerGains(separation ? listen : "original", names, mix, separation?.output_gain ?? 1));
    audioEngine.setLayerPans(layerPans(names, mix));
  }

  async function flushMix() {
    if (mixTimer) clearTimeout(mixTimer);
    mixTimer = null;
    const batch = [...pendingMix];
    pendingMix.clear();
    const results = await Promise.allSettled(batch.map(([trackId, patch]) => api.updateTrackMix(trackId, patch)));
    const failed = results.find((r): r is PromiseRejectedResult => r.status === "rejected");
    if (failed) set({ error: `Não foi possível salvar o mixer: ${errorMessage(failed.reason)}` });
  }

  /** Applies a channel change to the audio now and schedules saving it. */
  function editChannel(name: string, change: (current: ChannelMix) => ChannelMix) {
    const { separation, mix } = get();
    const track = separation?.stems.find((s) => s.stem_name === name);
    if (!track) return;
    const before = mix[name] ?? NEUTRAL_MIX;
    const after = change(before);
    // Touching the mixer while listening to the original switches to the stems, so it is heard.
    set({ mix: { ...mix, [name]: after }, listen: "stems" });
    applyLevels();
    const patch = mixPatch(before, after);
    if (Object.keys(patch).length === 0) return;
    pendingMix.set(track.id, { ...pendingMix.get(track.id), ...patch });
    if (mixTimer) clearTimeout(mixTimer);
    mixTimer = setTimeout(() => void flushMix(), MIX_SAVE_DELAY_MS);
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
      void flushMix();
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
        set({ peaks: Float32Array.from(peaks.data), loadingLabel: "Preparando áudio" });
        const rate = audioEngine.contextSampleRate;
        const [pcm] = await api.preparePlayback(project.id, rate, [track.id]);
        if (stale()) return;
        if (!pcm) throw new Error("O motor não preparou o áudio");
        await audioEngine.load(pcmLayer(dataDir, pcm, rate));
        if (stale()) return;
        set({ status: "ready", loadingLabel: null });
        void get().loadStems(null);
      } catch (error) {
        if (!stale()) set({ status: "error", error: errorMessage(error), loadingLabel: null });
      }
    },

    reset: () => {
      openGeneration += 1;
      void flushMix();
      audioEngine.unload();
      stemsGeneration += 1;
      set({ status: "empty", project: null, track: null, peaks: null, markers: [], selection: null, loopOn: false, ...NO_STEMS });
    },

    loadStems: async (separationId) => {
      const project = get().project;
      if (!project || !audioEngine.loaded) return;
      const generation = ++stemsGeneration;
      const stale = () => generation !== stemsGeneration || get().project?.id !== project.id;
      await flushMix(); // the list below must already carry the latest saved mix
      if (stale()) return;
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
        const rate = audioEngine.contextSampleRate;
        const [pcm, peaks] = await Promise.all([
          api.preparePlayback(project.id, rate, stems.map((s) => s.id)),
          Promise.all(stems.map(async (s) => [s.stem_name as string, Float32Array.from((await fetchPeaks(dataDir, s)).data)] as const)),
        ]);
        if (stale()) return;
        const byTrack = new Map(pcm.map((p) => [p.track_id, p]));
        await audioEngine.loadStems(
          stems.map((s) => {
            const file = byTrack.get(s.id);
            if (!file) throw new Error("O motor não preparou o áudio dos stems");
            return { name: s.stem_name as string, source: pcmLayer(dataDir, file, rate) };
          }),
        );
        if (stale()) return;
        set({
          separation,
          stemsStatus: "ready",
          stemPeaks: Object.fromEntries(peaks),
          mix: Object.fromEntries(stems.map((s) => [s.stem_name as string, mixFromTrack(s)])),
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

    setChannelGain: (name, gainDb) => editChannel(name, (c) => ({ ...c, gainDb: snapDb(gainDb) })),
    setChannelPan: (name, pan) =>
      editChannel(name, (c) => ({ ...c, pan: Number.isFinite(pan) ? Math.round(Math.min(Math.max(pan, -1), 1) * 100) / 100 : 0 })),
    toggleMute: (name) => editChannel(name, (c) => ({ ...c, muted: !c.muted })),
    toggleSolo: (name) => editChannel(name, (c) => ({ ...c, soloed: !c.soloed })),
    resetChannel: (name) => editChannel(name, () => ({ ...NEUTRAL_MIX })),

    resetMix: async () => {
      const { separation } = get();
      if (!separation) return;
      for (const stem of separation.stems) pendingMix.delete(stem.id);
      set({ mix: Object.fromEntries(separation.stems.map((s) => [s.stem_name ?? "", { ...NEUTRAL_MIX }])) });
      applyLevels();
      try {
        const saved = await api.resetMix(separation.id);
        if (get().separation?.id === saved.id) set({ separation: saved });
      } catch (error) {
        set({ error: `Não foi possível salvar o mixer: ${errorMessage(error)}` });
      }
    },

    flushMix,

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
