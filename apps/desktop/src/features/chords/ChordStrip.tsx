// Chord strip under the beat strip (Phase 06): sections and chords on the waveform's time axis,
// painted by a requestAnimationFrame loop like the beat strip. Click a chord: go to its start.
// Click a section: select it (the loop selection) and go to its start.

import { useEffect, useRef } from "react";

import { audioEngine } from "../../audio/engineInstance";
import { displayShift, useChordsStore } from "../../stores/chordsStore";
import { useStudioStore } from "../../stores/studioStore";
import { useEngineValue } from "../studio/useEngine";
import { waveView } from "../studio/waveView";
import { drawChords, hitTest } from "./chordDraw";

const HEIGHT = 36;

export function ChordStrip() {
  const ref = useRef<HTMLCanvasElement>(null);
  const analysis = useChordsStore((s) => s.analysis);
  const followPitch = useChordsStore((s) => s.followPitch);
  const chartShift = useChordsStore((s) => s.chartShift);
  const semitones = useEngineValue(["tempo", "load"], () => audioEngine.semitones);
  const shift = displayShift({ followPitch, chartShift }, semitones);

  useEffect(() => {
    const canvas = ref.current;
    if (!canvas || !analysis) return;
    let frame = 0;
    let lastKey = "";
    const tick = () => {
      frame = requestAnimationFrame(tick);
      const view = waveView();
      if (!view) return;
      const ratio = window.devicePixelRatio || 1;
      const width = Math.round(canvas.clientWidth * ratio);
      const height = Math.round(canvas.clientHeight * ratio);
      const position = audioEngine.position;
      const key = [width, height, view.scrollPx, view.pxPerSec, position].join("|");
      if (key === lastKey) return;
      lastKey = key;
      if (canvas.width !== width || canvas.height !== height) {
        canvas.width = width;
        canvas.height = height;
      }
      const g = canvas.getContext("2d");
      if (g) drawChords(g, width, height, ratio, { view, analysis, shift, position });
    };
    frame = requestAnimationFrame(tick);
    return () => cancelAnimationFrame(frame);
  }, [analysis, shift]);

  if (!analysis) return null;
  return (
    <canvas
      ref={ref}
      data-testid="chord-strip"
      className="mt-1 block w-full cursor-pointer rounded-sm bg-surface-2/40"
      style={{ height: HEIGHT }}
      aria-label="Seções e acordes (clique num acorde para ir até ele; numa seção para selecioná-la)"
      onPointerDown={(event) => {
        const view = waveView();
        if (!view) return;
        const rect = event.currentTarget.getBoundingClientRect();
        const target = hitTest(view, analysis, event.clientX - rect.left, event.clientY - rect.top);
        if (target?.kind === "chord") {
          audioEngine.seek(analysis.chords[target.index]!.start);
        } else if (target?.kind === "section") {
          const section = analysis.sections[target.index]!;
          useStudioStore.getState().setSelection({ start: section.start, end: section.end });
          audioEngine.seek(section.start);
        }
      }}
    />
  );
}
