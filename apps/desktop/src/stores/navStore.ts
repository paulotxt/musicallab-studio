import { create } from "zustand";

export type ScreenId = "dashboard" | "studio" | "separation" | "analysis" | "settings";

interface NavState {
  screen: ScreenId;
  /** Project the Studio should show; the Studio loads it when it changes. */
  studioProjectId: string | null;
  go: (screen: ScreenId) => void;
  openProject: (projectId: string) => void;
  closeProject: () => void;
}

export const useNavStore = create<NavState>((set) => ({
  screen: "dashboard",
  studioProjectId: null,
  go: (screen) => set({ screen }),
  openProject: (projectId) => set({ screen: "studio", studioProjectId: projectId }),
  closeProject: () => set({ studioProjectId: null }),
}));
