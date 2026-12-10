import "./styles/global.css";

import { StrictMode } from "react";
import { createRoot } from "react-dom/client";

import { App } from "./app/App";

const root = document.getElementById("root");
if (!root) throw new Error("#root element missing");

createRoot(root).render(
  <StrictMode>
    <App />
  </StrictMode>,
);

// Dev-only automation seam for in-app verification (docs/TESTING_STRATEGY.md): imports go through
// the same store path as the open dialog and drag-drop. Stripped from production builds.
if (import.meta.env.DEV) {
  void Promise.all([
    import("./stores/importStore"),
    import("./audio/engineInstance"),
    import("./stores/studioStore"),
    import("./stores/separationStore"),
    import("./stores/navStore"),
    import("./features/mixer/meters"),
    import("./features/studio/waveView"),
    import("./stores/beatsStore"),
    import("./dev/recorder"),
    import("./stores/chordsStore"),
    import("./stores/exportStore"),
  ]).then(([{ useImportStore }, { audioEngine, metronome }, { useStudioStore }, { useSeparationStore }, { useNavStore }, meters, view, { useBeatsStore }, { record }, { useChordsStore }, { useExportStore }]) => {
    Object.assign(window, {
      __mlabDev: {
        importFile: (path: string) => useImportStore.getState().start(path),
        engine: audioEngine,
        studio: () => useStudioStore.getState(),
        separation: () => useSeparationStore.getState(),
        nav: () => useNavStore.getState(),
        clips: () => meters.clipState(),
        view: () => view.waveView(),
        metronome,
        beats: () => useBeatsStore.getState(),
        chords: () => useChordsStore.getState(),
        exporter: () => useExportStore.getState(),
        record,
      },
    });
  });
}
