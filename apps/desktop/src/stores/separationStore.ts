import type { AiModel, HardwareReport, Job, Separation } from "@musicallab/shared-types";
import { create } from "zustand";

import { errorMessage } from "../lib/format";
import { api } from "../services/api";
import { useProjectsStore } from "./projectsStore";
import { useStudioStore } from "./studioStore";

const TERMINAL: ReadonlySet<Job["status"]> = new Set(["completed", "failed", "cancelled"]);
const POLL_MS = 300;
const sleep = (ms: number) => new Promise((resolve) => window.setTimeout(resolve, ms));

export async function pollJob(job: Job, onUpdate: (job: Job) => void): Promise<Job> {
  let current = job;
  while (!TERMINAL.has(current.status)) {
    await sleep(POLL_MS);
    current = await api.getJob(current.id);
    onUpdate(current);
  }
  return current;
}

interface SeparationState {
  models: AiModel[];
  hardware: HardwareReport | null;
  modelsError: string | null;
  /** Active or last download job per model id. */
  downloads: Record<string, Job>;
  separations: Record<string, Separation[]>;
  /** The separation job being followed (one at a time: the engine runs them on a single GPU queue). */
  job: Job | null;
  jobProjectId: string | null;
  jobModelId: string | null;
  error: string | null;

  loadModels: () => Promise<void>;
  download: (modelId: string) => Promise<void>;
  cancelDownload: (modelId: string) => Promise<void>;
  removeModel: (modelId: string) => Promise<void>;
  loadSeparations: (projectId: string) => Promise<void>;
  separate: (projectId: string, modelId: string) => Promise<void>;
  cancel: () => Promise<void>;
  deleteSeparation: (separation: Separation) => Promise<void>;
  dismissError: () => void;
}

export const useSeparationStore = create<SeparationState>((set, get) => {
  async function followDownload(modelId: string, job: Job) {
    set((s) => ({ downloads: { ...s.downloads, [modelId]: job } }));
    const done = await pollJob(job, (j) => set((s) => ({ downloads: { ...s.downloads, [modelId]: j } })));
    if (done.status === "failed") set({ modelsError: done.error_message ?? "O download falhou." });
    await get().loadModels();
  }

  return {
    models: [],
    hardware: null,
    modelsError: null,
    downloads: {},
    separations: {},
    job: null,
    jobProjectId: null,
    jobModelId: null,
    error: null,

    loadModels: async () => {
      try {
        const [models, hardware] = await Promise.all([api.listModels(), get().hardware ?? api.hardware()]);
        set({ models, hardware });
        // Resume following downloads started before (e.g. screen re-mounted).
        for (const model of models) {
          const job = model.download_job;
          if (job && get().downloads[model.id]?.id !== job.id) void followDownload(model.id, job);
        }
      } catch (error) {
        set({ modelsError: errorMessage(error) });
      }
    },

    download: async (modelId) => {
      set({ modelsError: null });
      try {
        await followDownload(modelId, await api.downloadModel(modelId));
      } catch (error) {
        set({ modelsError: errorMessage(error) });
      }
    },

    cancelDownload: async (modelId) => {
      const job = get().downloads[modelId];
      if (!job || TERMINAL.has(job.status)) return;
      try {
        await api.cancelJob(job.id);
      } catch (error) {
        set({ modelsError: errorMessage(error) });
      }
    },

    removeModel: async (modelId) => {
      try {
        await api.removeModel(modelId);
      } catch (error) {
        set({ modelsError: errorMessage(error) });
      }
      await get().loadModels();
    },

    loadSeparations: async (projectId) => {
      try {
        const list = await api.listSeparations(projectId);
        set((s) => ({ separations: { ...s.separations, [projectId]: list } }));
      } catch (error) {
        set({ error: errorMessage(error) });
      }
    },

    separate: async (projectId, modelId) => {
      const current = get().job;
      if (current && !TERMINAL.has(current.status)) {
        set({ error: "Aguarde a separação atual terminar." });
        return;
      }
      set({ error: null, job: null, jobProjectId: projectId, jobModelId: modelId });
      try {
        const result = await api.startSeparation(projectId, modelId);
        let separationId = result.separation?.id ?? null;
        if (result.job) {
          set({ job: result.job });
          const done = await pollJob(result.job, (job) => set({ job }));
          if (done.status === "failed") set({ error: done.error_message ?? "A separação falhou." });
          if (done.status !== "completed") {
            await get().loadSeparations(projectId);
            return;
          }
          separationId = null; // newest
        }
        await get().loadSeparations(projectId);
        void useProjectsStore.getState().load();
        const studio = useStudioStore.getState();
        if (studio.project?.id === projectId) await studio.loadStems(separationId);
      } catch (error) {
        set({ error: errorMessage(error) });
      }
    },

    cancel: async () => {
      const job = get().job;
      if (!job || TERMINAL.has(job.status)) return;
      try {
        set({ job: await api.cancelJob(job.id) });
      } catch (error) {
        set({ error: errorMessage(error) });
      }
    },

    deleteSeparation: async (separation) => {
      try {
        const studio = useStudioStore.getState();
        if (studio.separation?.id === separation.id) studio.clearStems();
        await api.deleteSeparation(separation.id);
      } catch (error) {
        set({ error: errorMessage(error) });
      }
      await get().loadSeparations(separation.project_id);
      const studio = useStudioStore.getState();
      if (studio.project?.id === separation.project_id && !studio.separation) await studio.loadStems(null);
    },

    dismissError: () => set({ error: null, modelsError: null }),
  };
});

export function isActive(job: Job | null | undefined): job is Job {
  return !!job && !TERMINAL.has(job.status);
}
