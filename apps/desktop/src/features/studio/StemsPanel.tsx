import { Headphones, LoaderCircle, Split, Volume2, VolumeX } from "lucide-react";
import { useEffect, useRef } from "react";

import { Button } from "../../components/common/Button";
import { useNavStore } from "../../stores/navStore";
import { isActive, useSeparationStore } from "../../stores/separationStore";
import { useStudioStore } from "../../stores/studioStore";
import { deviceLabel, stemColor, stemLabel } from "../separation/stems";

/** Overview of a stem's peaks ([min, max] pairs) across the whole song. */
function Sparkline({ peaks, color, dim }: { peaks: Float32Array | undefined; color: string; dim: boolean }) {
  const ref = useRef<HTMLCanvasElement>(null);
  useEffect(() => {
    const canvas = ref.current;
    if (!canvas || !peaks) return;
    const ratio = window.devicePixelRatio || 1;
    const width = canvas.clientWidth * ratio;
    const height = canvas.clientHeight * ratio;
    canvas.width = width;
    canvas.height = height;
    const g = canvas.getContext("2d");
    if (!g) return;
    g.clearRect(0, 0, width, height);
    g.fillStyle = color;
    const pairs = peaks.length / 2;
    const mid = height / 2;
    for (let x = 0; x < width; x++) {
      const from = Math.floor((x / width) * pairs);
      const to = Math.max(from + 1, Math.floor(((x + 1) / width) * pairs));
      let lo = 0;
      let hi = 0;
      for (let i = from; i < to; i++) {
        lo = Math.min(lo, peaks[i * 2] ?? 0);
        hi = Math.max(hi, peaks[i * 2 + 1] ?? 0);
      }
      g.fillRect(x, mid - hi * mid, 1, Math.max(1, (hi - lo) * mid));
    }
  }, [peaks, color]);
  return <canvas ref={ref} className={`h-6 w-full ${dim ? "opacity-25" : ""}`} />;
}

export function StemsPanel() {
  const { project, separation, stemsStatus, stemsError, stemPeaks, listen, stemOn, setListen, toggleStem, soloStem } =
    useStudioStore();
  const go = useNavStore((s) => s.go);
  const { job, jobProjectId, cancel, models } = useSeparationStore();
  const running = isActive(job) && jobProjectId === project?.id;

  return (
    <div data-testid="stems-panel">
      <h3 className="flex items-center gap-1.5 px-2 pb-2 text-xs font-semibold tracking-wider text-text-muted uppercase">
        <Split size={12} /> Stems
      </h3>
      {running && job && (
        <div className="mx-2 mb-2 flex flex-col gap-1 rounded-sm border border-border p-2 text-xs" role="status">
          <div className="flex items-center gap-2">
            <div className="h-1.5 flex-1 overflow-hidden rounded-full bg-surface-2">
              <div className="h-full bg-accent" style={{ width: `${((job.progress ?? 0) * 100).toFixed(1)}%` }} />
            </div>
            <span className="tabular">{Math.round((job.progress ?? 0) * 100)}%</span>
            <Button compact variant="ghost" onClick={() => void cancel()}>
              Cancelar
            </Button>
          </div>
          <span className="text-[11px] text-text-muted">
            {job.status === "pending" ? "Na fila (aguardando a GPU)" : (job.progress_label ?? "Preparando")}
          </span>
        </div>
      )}
      {stemsStatus === "none" && !running && (
        <div className="flex flex-col gap-2 px-2 text-xs text-text-muted">
          <p>Esta música ainda não foi separada.</p>
          <Button compact icon={<Split size={12} />} onClick={() => go("separation")}>
            Separar em stems…
          </Button>
        </div>
      )}
      {stemsStatus === "loading" && (
        <p className="flex items-center gap-1.5 px-2 text-xs text-text-muted">
          <LoaderCircle size={12} className="animate-spin" /> Carregando stems…
        </p>
      )}
      {stemsStatus === "error" && <p className="px-2 text-xs text-danger">{stemsError}</p>}
      {stemsStatus === "ready" && separation && (
        <div className="flex flex-col gap-2">
          <div className="mx-2 flex rounded-sm border border-border p-0.5 text-xs" role="radiogroup" aria-label="O que ouvir">
            {(["original", "stems"] as const).map((mode) => (
              <button
                key={mode}
                type="button"
                role="radio"
                aria-checked={listen === mode}
                className={`flex h-6 flex-1 items-center justify-center gap-1 rounded-sm ${
                  listen === mode ? "bg-surface-3 text-text" : "text-text-muted hover:text-text"
                }`}
                onClick={() => setListen(mode)}
              >
                <Headphones size={11} /> {mode === "original" ? "Original" : "Stems"}
              </button>
            ))}
          </div>
          <ul className="flex flex-col">
            {separation.stems.map((track) => {
              const name = track.stem_name ?? "";
              const on = stemOn[name] !== false;
              const audible = listen === "stems" && on;
              return (
                <li key={track.id} className="flex items-center gap-1.5 px-2 py-0.5" data-stem={name}>
                  <button
                    type="button"
                    className="flex h-6 w-6 shrink-0 items-center justify-center rounded-sm hover:bg-surface-2"
                    aria-label={on ? `Silenciar ${stemLabel(name)}` : `Ligar ${stemLabel(name)}`}
                    aria-pressed={on}
                    onClick={() => toggleStem(name)}
                  >
                    {on ? <Volume2 size={13} /> : <VolumeX size={13} className="text-text-muted" />}
                  </button>
                  <span className="w-16 shrink-0 truncate text-xs" style={{ color: stemColor(name) }}>
                    {stemLabel(name)}
                  </span>
                  <div className="min-w-0 flex-1">
                    <Sparkline peaks={stemPeaks[name]} color={stemColor(name)} dim={!audible} />
                  </div>
                  <button
                    type="button"
                    className="h-6 w-6 shrink-0 rounded-sm text-[11px] font-semibold text-text-muted hover:bg-surface-2 hover:text-text"
                    aria-label={`Solo ${stemLabel(name)}`}
                    title="Solo"
                    onClick={() => soloStem(name)}
                  >
                    S
                  </button>
                </li>
              );
            })}
          </ul>
          <p className="px-2 text-[11px] text-text-muted">
            {models.find((m) => m.id === separation.model_id)?.name ?? separation.model_id} · {deviceLabel(separation.device)}
            {separation.device !== "cache" && ` · ${separation.processing_s.toFixed(1)} s`}
          </p>
        </div>
      )}
    </div>
  );
}
