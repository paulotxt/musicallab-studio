import type { Job } from "@musicallab/shared-types";
import { create } from "zustand";

import { errorMessage } from "../lib/format";
import { api } from "../services/api";
import { useNavStore } from "./navStore";
import { useProjectsStore } from "./projectsStore";
import { useStudioStore } from "./studioStore";

/** Extensions offered in the open dialog; the engine validates again (security.validate_source_path). */
export const AUDIO_EXTENSIONS = ["mp3", "wav", "flac", "m4a", "aac", "ogg"] as const;

const TERMINAL: ReadonlySet<Job["status"]> = new Set(["completed", "failed", "cancelled"]);
const POLL_MS = 250;

export function hasAudioExtension(path: string): boolean {
  const ext = path.split(".").pop()?.toLowerCase() ?? "";
  return (AUDIO_EXTENSIONS as readonly string[]).includes(ext);
}

export function fileNameOf(path: string): string {
  return path.split(/[\\/]/).pop() ?? path;
}

interface ImportState {
  job: Job | null;
  fileName: string | null;
  error: string | null;
  busy: boolean;
  /** Imports into a new project (projectId null) or into an existing empty one. */
  start: (sourcePath: string, projectId?: string | null) => Promise<void>;
  cancel: () => Promise<void>;
  dismiss: () => void;
}

const sleep = (ms: number) => new Promise((resolve) => window.setTimeout(resolve, ms));

export const useImportStore = create<ImportState>((set, get) => ({
  job: null,
  fileName: null,
  error: null,
  busy: false,

  start: async (sourcePath, projectId = null) => {
    if (get().busy) {
      set({ error: "Aguarde a importação atual terminar." });
      return;
    }
    if (!hasAudioExtension(sourcePath)) {
      set({ error: `Formato não suportado: ${fileNameOf(sourcePath)}`, job: null, fileName: null });
      return;
    }
    set({ busy: true, error: null, fileName: fileNameOf(sourcePath), job: null });
    try {
      let job = projectId ? await api.importInto(projectId, sourcePath) : (await api.importNew(sourcePath)).job;
      set({ job });
      void useProjectsStore.getState().load();
      while (!TERMINAL.has(job.status)) {
        await sleep(POLL_MS);
        job = await api.getJob(job.id);
        set({ job });
      }
      void useProjectsStore.getState().load();
      if (job.status === "completed" && job.project_id) {
        const nav = useNavStore.getState();
        // Importing into the project already shown in the Studio: reload it in place.
        if (nav.studioProjectId === job.project_id) void useStudioStore.getState().open(job.project_id);
        nav.openProject(job.project_id);
        set({ job: null, fileName: null });
      } else if (job.status === "failed") {
        set({ error: job.error_message ?? "A importação falhou." });
      }
    } catch (error) {
      set({ error: errorMessage(error) });
    } finally {
      set({ busy: false });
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

  dismiss: () => set({ job: null, fileName: null, error: null }),
}));
