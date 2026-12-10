import type { EngineStatus, Health } from "@musicallab/shared-types";
import { create } from "zustand";

import { errorMessage } from "../lib/format";
import { api } from "../services/api";
import { getTransport } from "../services/transport";

interface EngineState {
  status: EngineStatus | null;
  health: Health | null;
  healthError: string | null;
  restarting: boolean;
  refresh: () => Promise<void>;
  restart: () => Promise<void>;
}

export const useEngineStore = create<EngineState>((set) => ({
  status: null,
  health: null,
  healthError: null,
  restarting: false,

  refresh: async () => {
    let status: EngineStatus;
    try {
      status = await getTransport().status();
    } catch (error) {
      set({ status: null, health: null, healthError: errorMessage(error) });
      return;
    }
    if (status.state !== "ready") {
      set({ status, health: null, healthError: status.error });
      return;
    }
    try {
      set({ status, health: await api.health(), healthError: null });
    } catch (error) {
      set({ status, health: null, healthError: errorMessage(error) });
    }
  },

  restart: async () => {
    set({ restarting: true });
    try {
      // Resolves once the new engine is ready (or failed), so callers can reload what it serves.
      let status = await getTransport().restart();
      set({ status });
      for (let i = 0; i < 240 && status.state === "starting"; i++) {
        await new Promise((resolve) => setTimeout(resolve, 500));
        status = await getTransport().status();
        set({ status });
      }
    } catch (error) {
      set({ healthError: errorMessage(error) });
    } finally {
      set({ restarting: false });
    }
  },
}));
