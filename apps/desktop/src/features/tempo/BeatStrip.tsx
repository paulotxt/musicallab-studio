// Beat strip under the main waveform: beats and numbered bars on the same time axis, painted by a
// requestAnimationFrame loop like the stem lanes. Click: go to the nearest beat (within 8 px).

import { useEffect, useRef } from "react";

import { audioEngine } from "../../audio/engineInstance";
import { useBeatsStore } from "../../stores/beatsStore";
import { timeAtX } from "../studio/laneDraw";
import { waveView } from "../studio/waveView";
import { drawBeats, snapToBeat } from "./beatDraw";

const HEIGHT = 20;

export function BeatStrip() {
  const ref = useRef<HTMLCanvasElement>(null);
  const beats = useBeatsStore((s) => s.beats);

  useEffect(() => {
    const canvas = ref.current;
    if (!canvas || !beats) return;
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
      if (g) drawBeats(g, width, height, ratio, { view, beats: beats.beats, downbeats: beats.downbeats, position, minSpacing: 5 });
    };
    frame = requestAnimationFrame(tick);
    return () => cancelAnimationFrame(frame);
  }, [beats]);

  if (!beats) return null;
  return (
    <canvas
      ref={ref}
      data-testid="beat-strip"
      className="mt-1 block w-full cursor-pointer rounded-sm bg-surface-2/40"
      style={{ height: HEIGHT }}
      aria-label="Batidas e compassos (clique para ir à batida)"
      onPointerDown={(event) => {
        const view = waveView();
        if (!view) return;
        const x = event.clientX - event.currentTarget.getBoundingClientRect().left;
        audioEngine.seek(snapToBeat(beats.beats, timeAtX(view, x), 8 / view.pxPerSec));
      }}
    />
  );
}
