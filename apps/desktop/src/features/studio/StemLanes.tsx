// One lane per stem under the main waveform, on the same time axis: the separated audio side by
// side on screen. Canvases are painted by one requestAnimationFrame loop that reads the main
// waveform's scroll/zoom (waveView), the audio clock and the store — no React re-render per frame.
// Lane headers are React and share the mixer's state (same actions as the mixer strips).

import { useEffect, useRef } from "react";

import { audioEngine } from "../../audio/engineInstance";
import { useBeatsStore } from "../../stores/beatsStore";
import { useStudioStore } from "../../stores/studioStore";
import { dbToGain, FADER_STEP_DB, formatDb, isAudible, MAX_DB, MIN_DB, NEUTRAL_MIX } from "../mixer/mix";
import { stemColor, stemLabel } from "../separation/stems";
import { drawLane, timeAtX } from "./laneDraw";
import { waveView } from "./waveView";

const LANE_HEIGHT = 44;
const NO_BARS: number[] = [];

function LaneCanvas({ name }: { name: string }) {
  const ref = useRef<HTMLCanvasElement>(null);

  useEffect(() => {
    const canvas = ref.current;
    if (!canvas) return;
    let frame = 0;
    let lastKey = "";
    const tick = () => {
      frame = requestAnimationFrame(tick);
      const view = waveView();
      const studio = useStudioStore.getState();
      const peaks = studio.stemPeaks[name];
      const downbeats = useBeatsStore.getState().beats?.downbeats ?? NO_BARS;
      const duration = audioEngine.duration;
      if (!view || !peaks || duration <= 0) return;
      const ratio = window.devicePixelRatio || 1;
      const width = Math.round(canvas.clientWidth * ratio);
      const height = Math.round(canvas.clientHeight * ratio);
      const position = audioEngine.position;
      const channel = studio.mix[name] ?? NEUTRAL_MIX;
      const audible = studio.listen === "stems" && isAudible(name, studio.mix);
      // Repaint only when something visible changed (always while playing: the playhead moves).
      const key = [width, height, view.scrollPx, view.pxPerSec, position, channel.gainDb, audible, studio.selection?.start,
        studio.selection?.end, studio.loopOn, studio.markers.length, peaks.length, downbeats.length, downbeats[0]].join("|");
      if (key === lastKey) return;
      lastKey = key;
      if (canvas.width !== width || canvas.height !== height) {
        canvas.width = width;
        canvas.height = height;
      }
      const g = canvas.getContext("2d");
      if (!g) return;
      drawLane(g, width, height, ratio, {
        peaks,
        rate: peaks.length / 2 / duration,
        duration,
        view,
        position,
        color: stemColor(name),
        gain: dbToGain(channel.gainDb),
        audible,
        selection: studio.selection,
        loopOn: studio.loopOn,
        markers: studio.markers.map((m) => m.time_s),
        downbeats,
      });
    };
    frame = requestAnimationFrame(tick);
    return () => cancelAnimationFrame(frame);
  }, [name]);

  return (
    <canvas
      ref={ref}
      data-lane-canvas={name}
      className="block w-full cursor-text rounded-sm bg-surface-2/50"
      style={{ height: LANE_HEIGHT }}
      aria-label={`Forma de onda de ${stemLabel(name)} (clique para posicionar)`}
      onPointerDown={(event) => {
        const view = waveView();
        if (!view) return;
        const x = event.clientX - event.currentTarget.getBoundingClientRect().left;
        audioEngine.seek(timeAtX(view, x));
      }}
    />
  );
}

function LaneHeader({ name }: { name: string }) {
  const channel = useStudioStore((s) => s.mix[name] ?? NEUTRAL_MIX);
  const heard = useStudioStore((s) => s.listen === "stems" && isAudible(name, s.mix));
  const { setChannelGain, toggleMute, toggleSolo } = useStudioStore.getState();
  const label = stemLabel(name);
  const toggle = (on: boolean, onClass: string) =>
    `h-5 w-6 rounded-sm text-[10px] font-semibold ${on ? onClass : "bg-surface-2 text-text-muted hover:text-text"}`;
  return (
    <div className="flex h-6 items-center gap-2 text-xs">
      <span className="h-2.5 w-2.5 shrink-0 rounded-full" style={{ background: stemColor(name) }} />
      <span className="w-20 truncate font-semibold" style={{ color: stemColor(name) }}>
        {label}
      </span>
      <button
        type="button"
        aria-label={`Mudo da faixa ${label}`}
        aria-pressed={channel.muted}
        title="Mudo"
        className={toggle(channel.muted, "bg-warning text-black")}
        onClick={() => toggleMute(name)}
      >
        M
      </button>
      <button
        type="button"
        aria-label={`Solo da faixa ${label}`}
        aria-pressed={channel.soloed}
        title="Solo"
        className={toggle(channel.soloed, "bg-accent text-white")}
        onClick={() => toggleSolo(name)}
      >
        S
      </button>
      <input
        type="range"
        min={MIN_DB}
        max={MAX_DB}
        step={FADER_STEP_DB}
        value={channel.gainDb}
        aria-label={`Volume da faixa ${label}`}
        aria-valuetext={`${formatDb(channel.gainDb)} dB`}
        title="Duplo clique: 0 dB"
        className="w-28 accent-accent"
        onChange={(e) => setChannelGain(name, Number(e.target.value))}
        onDoubleClick={() => setChannelGain(name, 0)}
      />
      <span className="tabular w-14 text-[11px] text-text-muted">{formatDb(channel.gainDb)} dB</span>
      {!heard && <span className="text-[11px] text-text-muted">sem som</span>}
    </div>
  );
}

/** The separated stems, one lane each, aligned with the main waveform above. */
export function StemLanes() {
  const separation = useStudioStore((s) => s.separation);
  const stemsStatus = useStudioStore((s) => s.stemsStatus);
  if (stemsStatus !== "ready" || !separation) return null;
  const names = separation.stems.map((s) => s.stem_name ?? "").filter(Boolean);
  return (
    <div className="mt-2 flex flex-col gap-1.5 border-t border-border pt-2" data-testid="stem-lanes" aria-label="Faixas separadas">
      {names.map((name) => (
        <div key={name} data-lane={name}>
          <LaneHeader name={name} />
          <LaneCanvas name={name} />
        </div>
      ))}
    </div>
  );
}
