// WaveSurfer renders the precomputed peaks, the time ruler, the loop selection and the markers.
// Playback and time come from the AudioEngine through EngineMediaAdapter (ADR-011).

import { useEffect, useRef, useState } from "react";
import WaveSurfer from "wavesurfer.js";
import RegionsPlugin, { type Region } from "wavesurfer.js/dist/plugins/regions.esm.js";
import TimelinePlugin from "wavesurfer.js/dist/plugins/timeline.esm.js";

import { EngineMediaAdapter } from "../../audio/EngineMediaAdapter";
import { audioEngine } from "../../audio/engineInstance";
import { pixelsPerSecond, useStudioStore } from "../../stores/studioStore";
import { clearWaveView, setWaveView } from "./waveView";

const SELECTION_ID = "selection";
const MARKER_PREFIX = "marker:";

// Canvas colors cannot use CSS variables directly; read the design tokens once.
function token(name: string, fallback: string): string {
  const value = getComputedStyle(document.documentElement).getPropertyValue(name).trim();
  return value || fallback;
}

function markerLabel(text: string): HTMLElement {
  const el = document.createElement("span");
  el.textContent = text; // textContent: user labels are never parsed as HTML
  // WaveSurfer renders inside a shadow root, so page CSS does not reach this element.
  Object.assign(el.style, {
    display: "inline-block",
    padding: "1px 4px",
    borderRadius: "4px",
    background: token("--color-warning", "#e9a23b"),
    color: token("--color-bg", "#101114"),
    fontSize: "11px",
    fontWeight: "600",
    whiteSpace: "nowrap",
    fontFamily: "inherit",
  });
  return el;
}

export function Waveform() {
  const containerRef = useRef<HTMLDivElement>(null);
  const wsRef = useRef<WaveSurfer | null>(null);
  const regionsRef = useRef<ReturnType<typeof RegionsPlugin.create> | null>(null);
  const [fitPps, setFitPps] = useState(0);

  const peaks = useStudioStore((s) => s.peaks);
  const duration = useStudioStore((s) => s.track?.duration_s ?? 0);
  const markers = useStudioStore((s) => s.markers);
  const selection = useStudioStore((s) => s.selection);
  const loopOn = useStudioStore((s) => s.loopOn);
  const zoomLevel = useStudioStore((s) => s.zoomLevel);

  // Create WaveSurfer once per loaded song.
  useEffect(() => {
    const container = containerRef.current;
    if (!container || !peaks || duration <= 0) return;

    const adapter = new EngineMediaAdapter(audioEngine);
    const regions = RegionsPlugin.create();
    const accent = token("--color-accent", "#7c6cf2");
    const ws = WaveSurfer.create({
      container,
      // The one sanctioned cast: the adapter implements the media surface WaveSurfer's Player uses.
      media: adapter as unknown as HTMLMediaElement,
      peaks: [peaks],
      duration: audioEngine.loaded ? audioEngine.duration : duration,
      height: 180,
      waveColor: token("--color-text-muted", "#969aa5"),
      progressColor: accent,
      cursorColor: token("--color-text", "#f4f4f5"),
      cursorWidth: 1,
      barWidth: 0,
      normalize: false,
      interact: true,
      dragToSeek: false,
      autoScroll: true,
      autoCenter: true,
      hideScrollbar: false,
      plugins: [
        regions,
        TimelinePlugin.create({
          insertPosition: "beforebegin",
          height: 18,
          style: { color: token("--color-text-muted", "#969aa5"), fontSize: "10px" },
        }),
      ],
    });
    wsRef.current = ws;
    regionsRef.current = regions;

    regions.enableDragSelection({ color: "rgba(124, 108, 242, 0.18)", drag: true, resize: true });

    const isMarker = (r: Region) => r.id.startsWith(MARKER_PREFIX);
    const store = useStudioStore.getState;

    regions.on("region-created", (region) => {
      if (isMarker(region) || region.id === SELECTION_ID) return;
      // A new drag selection replaces the previous one.
      regions.getRegions().forEach((r) => r.id === SELECTION_ID && r.remove());
      region.setOptions({ id: SELECTION_ID });
      store().setSelection({ start: region.start, end: region.end });
    });
    regions.on("region-updated", (region) => {
      if (region.id === SELECTION_ID) store().setSelection({ start: region.start, end: region.end });
      else if (isMarker(region)) {
        void store().updateMarker(region.id.slice(MARKER_PREFIX.length), { time_s: region.start });
      }
    });

    const measure = () => setFitPps(container.clientWidth / Math.max(duration, 0.001));
    measure();
    const observer = new ResizeObserver(measure);
    observer.observe(container);

    return () => {
      observer.disconnect();
      clearWaveView(ws);
      ws.destroy();
      adapter.destroy();
      wsRef.current = null;
      regionsRef.current = null;
    };
  }, [peaks, duration]);

  // Zoom.
  useEffect(() => {
    const ws = wsRef.current;
    if (!ws || fitPps <= 0) return;
    const pps = pixelsPerSecond(zoomLevel, fitPps);
    const apply = () => {
      ws.zoom(pps);
      setWaveView(ws, pps); // the stem lanes and the beat strip follow this view
    };
    // zoom() throws "No audio loaded" until WaveSurfer has taken in the peaks.
    if (ws.getDecodedData()) apply();
    else return ws.once("decode", apply);
  }, [zoomLevel, fitPps]);

  // Selection from the store (cleared with Escape / button).
  useEffect(() => {
    const regions = regionsRef.current;
    if (!regions) return;
    const current = regions.getRegions().find((r) => r.id === SELECTION_ID);
    if (!selection) {
      current?.remove();
      return;
    }
    const color = loopOn ? "rgba(124, 108, 242, 0.32)" : "rgba(124, 108, 242, 0.18)";
    if (current) current.setOptions({ start: selection.start, end: selection.end, color });
    else regions.addRegion({ id: SELECTION_ID, start: selection.start, end: selection.end, color });
  }, [selection, loopOn]);

  // Markers: diff the regions against the store.
  useEffect(() => {
    const regions = regionsRef.current;
    if (!regions) return;
    const wanted = new Map(markers.map((m) => [MARKER_PREFIX + m.id, m]));
    for (const region of regions.getRegions()) {
      if (!region.id.startsWith(MARKER_PREFIX)) continue;
      const marker = wanted.get(region.id);
      if (!marker) region.remove();
      else {
        if (Math.abs(region.start - marker.time_s) > 1e-3) region.setOptions({ start: marker.time_s });
        if (region.content?.textContent !== marker.label) region.setContent(markerLabel(marker.label));
        wanted.delete(region.id);
      }
    }
    for (const [id, marker] of wanted) {
      regions.addRegion({
        id,
        start: marker.time_s,
        color: token("--color-warning", "#e9a23b"),
        content: markerLabel(marker.label),
        drag: true,
        resize: false,
      });
    }
  }, [markers, peaks]);

  return (
    <div ref={containerRef} className="studio-waveform" aria-label="Forma de onda" />
  );
}
