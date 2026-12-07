import type { Project } from "@musicallab/shared-types";
import { create } from "zustand";

import { errorMessage } from "../lib/format";
import { api } from "../services/api";

interface ProjectsState {
  items: Project[];
  query: string;
  loading: boolean;
  error: string | null;
  setQuery: (query: string) => void;
  load: () => Promise<void>;
  create: (name: string) => Promise<boolean>;
  rename: (id: string, name: string) => Promise<boolean>;
  remove: (id: string) => Promise<boolean>;
}

export const useProjectsStore = create<ProjectsState>((set, get) => {
  async function mutate(action: () => Promise<unknown>): Promise<boolean> {
    try {
      await action();
      await get().load();
      return true;
    } catch (error) {
      set({ error: errorMessage(error) });
      return false;
    }
  }

  return {
    items: [],
    query: "",
    loading: false,
    error: null,

    setQuery: (query) => set({ query }),

    load: async () => {
      set({ loading: true });
      try {
        set({ items: await api.listProjects(get().query), error: null });
      } catch (error) {
        set({ error: errorMessage(error) });
      } finally {
        set({ loading: false });
      }
    },

    create: (name) => mutate(() => api.createProject(name)),
    rename: (id, name) => mutate(() => api.renameProject(id, name)),
    remove: (id) => mutate(() => api.deleteProject(id)),
  };
});
