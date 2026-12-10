// Keyboard shortcuts of the Studio. Pure mapping (testable) + a hook that installs it.

import { useEffect } from "react";

import { audioEngine } from "../../audio/engineInstance";
import { useBeatsStore } from "../../stores/beatsStore";
import { useChordsStore } from "../../stores/chordsStore";
import { useStudioStore } from "../../stores/studioStore";
import { chordStep, sectionStep } from "../chords/chordNav";
import { SKIP_SECONDS } from "./TransportBar";

export type StudioAction =
  | { type: "toggle" }
  | { type: "seek"; to: "start" | "end" }
  | { type: "skip"; seconds: number }
  | { type: "loop" }
  | { type: "marker" }
  | { type: "zoom"; delta: number }
  | { type: "zoomReset" }
  | { type: "clearSelection" }
  | { type: "chord"; direction: 1 | -1 }
  | { type: "section"; direction: 1 | -1 };

export const SHORTCUTS: { keys: string; action: string }[] = [
  { keys: "Espaço", action: "Reproduzir / pausar" },
  { keys: "Home / End", action: "Início / fim" },
  { keys: "← / →", action: `Voltar / avançar ${SKIP_SECONDS} s (Shift: 1 s)` },
  { keys: "L", action: "Ligar / desligar loop da seleção" },
  { keys: "M", action: "Adicionar marcador" },
  { keys: "+ / − / 0", action: "Zoom / ajustar à tela" },
  { keys: "Esc", action: "Limpar seleção" },
  { keys: ", / .", action: "Acorde anterior / próximo" },
  { keys: "< / >", action: "Parte anterior / próxima" },
];

export function actionForKey(event: Pick<KeyboardEvent, "key" | "shiftKey" | "ctrlKey" | "metaKey" | "altKey">): StudioAction | null {
  if (event.ctrlKey || event.metaKey || event.altKey) return null;
  const step = event.shiftKey ? 1 : SKIP_SECONDS;
  switch (event.key) {
    case " ":
      return { type: "toggle" };
    case "Home":
      return { type: "seek", to: "start" };
    case "End":
      return { type: "seek", to: "end" };
    case "ArrowLeft":
      return { type: "skip", seconds: -step };
    case "ArrowRight":
      return { type: "skip", seconds: step };
    case "l":
    case "L":
      return { type: "loop" };
    case "m":
    case "M":
      return { type: "marker" };
    case "+":
    case "=":
      return { type: "zoom", delta: 1 };
    case "-":
    case "_":
      return { type: "zoom", delta: -1 };
    case "0":
      return { type: "zoomReset" };
    case "Escape":
      return { type: "clearSelection" };
    case ",":
      return { type: "chord", direction: -1 };
    case ".":
      return { type: "chord", direction: 1 };
    case "<":
      return { type: "section", direction: -1 };
    case ">":
      return { type: "section", direction: 1 };
    default:
      return null;
  }
}

/** Keys a focused slider (fader, pan, volume, zoom) uses itself. */
const SLIDER_KEYS = new Set(["ArrowLeft", "ArrowRight", "ArrowUp", "ArrowDown", "Home", "End", "PageUp", "PageDown"]);

/**
 * Whether the focused element keeps the key. Text fields keep every key. A slider keeps only its
 * own navigation keys, so Space/L/M/Esc/zoom still work right after touching a fader — and the
 * arrows/Home/End move the slider instead of seeking (which would restart the audio sources).
 */
export function focusKeepsKey(target: EventTarget | null, key: string): boolean {
  if (!(target instanceof HTMLElement)) return false;
  if (target.isContentEditable || target.tagName === "TEXTAREA" || target.tagName === "SELECT") return true;
  if (target instanceof HTMLInputElement) return target.type === "range" ? SLIDER_KEYS.has(key) : true;
  return false;
}

export function useStudioShortcuts(enabled: boolean): void {
  useEffect(() => {
    if (!enabled) return;
    const onKey = (event: KeyboardEvent) => {
      if (focusKeepsKey(event.target, event.key) || document.querySelector("[role=dialog]")) return;
      const action = actionForKey(event);
      if (!action) return;
      event.preventDefault(); // also stops Space from "clicking" a focused button
      const studio = useStudioStore.getState();
      switch (action.type) {
        case "toggle":
          void useBeatsStore.getState().togglePlay();
          break;
        case "seek":
          audioEngine.seek(action.to === "start" ? 0 : audioEngine.duration);
          break;
        case "skip":
          audioEngine.skip(action.seconds);
          break;
        case "loop":
          studio.toggleLoop();
          break;
        case "marker":
          void studio.addMarker(audioEngine.position);
          break;
        case "zoom":
          studio.setZoom(studio.zoomLevel + action.delta);
          break;
        case "zoomReset":
          studio.setZoom(0);
          break;
        case "clearSelection":
          studio.setSelection(null);
          break;
        case "chord":
        case "section": {
          const analysis = useChordsStore.getState().analysis;
          if (!analysis) break;
          const to = action.type === "chord"
            ? chordStep(analysis.chords, audioEngine.position, action.direction)
            : sectionStep(analysis.sections, audioEngine.position, action.direction);
          if (to !== null) audioEngine.seek(to);
          break;
        }
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [enabled]);
}
