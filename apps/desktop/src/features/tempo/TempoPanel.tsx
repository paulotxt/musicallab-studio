// Studio side panel "Tempo" (Phase 05): beat detection (Beat This!, local), BPM and meter,
// grid corrections, tap tempo, metronome and count-in.

import { Activity, Hand, LoaderCircle, RotateCcw } from "lucide-react";

import { audioEngine } from "../../audio/engineInstance";
import { Button } from "../../components/common/Button";
import { detecting, useBeatsStore } from "../../stores/beatsStore";
import { doubleTempo, halveTempo, MAX_BEATS_PER_BAR, setBeatsPerBar, setDownbeatAt, shiftGrid, tapBpm } from "./gridEdit";

const NUDGE_S = 0.01;

function formatBpm(bpm: number | null): string {
  return bpm === null ? "—" : bpm.toFixed(1).replace(".", ",");
}

function DetectButton() {
  const status = useBeatsStore((s) => s.status);
  const job = useBeatsStore((s) => s.job);
  const beats = useBeatsStore((s) => s.beats);
  const detect = useBeatsStore((s) => s.detect);
  const busy = detecting({ status, job });
  const progress = job?.progress;
  const label =
    status === "downloading"
      ? "Baixando modelo…"
      : busy
        ? `${job?.progress_label ?? "Analisando"}${progress != null ? ` ${Math.round(progress * 100)}%` : ""}…`
        : beats
          ? "Detectar de novo"
          : "Detectar batidas";
  // An existing analysis is served from the cache; "detect again" only matters before one exists.
  if (beats && !busy) return null;
  return (
    <Button
      compact
      icon={busy ? <LoaderCircle size={13} className="animate-spin" /> : <Activity size={13} />}
      disabled={busy || status !== "idle"}
      onClick={() => void detect()}
    >
      {label}
    </Button>
  );
}

function GridTools() {
  const beats = useBeatsStore((s) => s.beats)!;
  const status = useBeatsStore((s) => s.status);
  const taps = useBeatsStore((s) => s.taps);
  const { edit, restore, tap, applyTaps } = useBeatsStore.getState();
  const busy = status !== "idle";
  const tapped = tapBpm(taps);
  const tool = "h-7 rounded-sm bg-surface-2 px-2 text-xs hover:bg-surface-2/70 disabled:opacity-40";
  return (
    <div className="flex flex-col gap-2 px-2">
      <div className="flex flex-wrap gap-1">
        <button type="button" className={tool} disabled={busy} title="O modelo contou batidas demais" onClick={() => void edit(halveTempo)}>
          ½×
        </button>
        <button type="button" className={tool} disabled={busy} title="O modelo contou metade das batidas" onClick={() => void edit(doubleTempo)}>
          2×
        </button>
        <button type="button" className={tool} disabled={busy} title="Adiantar a grade 10 ms"
          onClick={() => void edit((g) => shiftGrid(g, -NUDGE_S, audioEngine.duration))}>
          −10 ms
        </button>
        <button type="button" className={tool} disabled={busy} title="Atrasar a grade 10 ms"
          onClick={() => void edit((g) => shiftGrid(g, NUDGE_S, audioEngine.duration))}>
          +10 ms
        </button>
        <button type="button" className={tool} disabled={busy} title="A batida mais próxima da posição atual vira o 1º tempo do compasso"
          onClick={() => void edit((g) => setDownbeatAt(g, audioEngine.position))}>
          1º tempo aqui
        </button>
      </div>
      <div className="flex items-center gap-2 text-xs">
        <label className="flex items-center gap-1.5">
          <span className="text-text-muted">Compasso</span>
          <select
            className="h-7 rounded-sm border border-border bg-surface px-1 text-xs"
            value={beats.beats_per_bar}
            disabled={busy}
            onChange={(e) => void edit((g) => setBeatsPerBar(g, Number(e.target.value)))}
          >
            {Array.from({ length: MAX_BEATS_PER_BAR - 1 }, (_, i) => i + 2).map((n) => (
              <option key={n} value={n}>
                {n} tempos
              </option>
            ))}
          </select>
        </label>
        {beats.edited && (
          <Button compact variant="ghost" icon={<RotateCcw size={12} />} disabled={busy} title="Voltar à grade detectada" onClick={() => void restore()}>
            Restaurar
          </Button>
        )}
      </div>
      <div className="flex items-center gap-2 text-xs">
        <Button compact icon={<Hand size={12} />} title="Toque no ritmo durante a reprodução (4 toques ou mais)" onClick={tap}>
          Tap
        </Button>
        <span className="tabular text-text-muted">{tapped === null ? `${taps.length} toque(s)` : `${formatBpm(tapped)} BPM`}</span>
        {tapped !== null && (
          <Button compact variant="ghost" disabled={busy} title="Substituir a grade por uma grade fixa neste andamento" onClick={() => void applyTaps()}>
            Usar
          </Button>
        )}
      </div>
    </div>
  );
}

function MetronomeTools() {
  const on = useBeatsStore((s) => s.metronomeOn);
  const volume = useBeatsStore((s) => s.metronomeVolume);
  const countIn = useBeatsStore((s) => s.countInBars);
  const { setMetronome, setMetronomeVolume, setCountIn } = useBeatsStore.getState();
  return (
    <div className="flex flex-col gap-2 px-2 text-xs">
      <div className="flex items-center gap-2">
        <label className="flex items-center gap-1.5">
          <input type="checkbox" className="accent-accent" checked={on} onChange={(e) => setMetronome(e.target.checked)} />
          Metrônomo
        </label>
        <input
          type="range"
          min={0}
          max={1}
          step={0.05}
          value={volume}
          aria-label="Volume do metrônomo"
          className="w-24 accent-accent"
          onChange={(e) => setMetronomeVolume(Number(e.target.value))}
        />
      </div>
      <label className="flex items-center gap-1.5">
        <span className="text-text-muted">Contagem antes de tocar</span>
        <select className="h-7 rounded-sm border border-border bg-surface px-1 text-xs" value={countIn} onChange={(e) => setCountIn(Number(e.target.value))}>
          <option value={0}>Sem contagem</option>
          <option value={1}>1 compasso</option>
          <option value={2}>2 compassos</option>
        </select>
      </label>
    </div>
  );
}

export function TempoPanel() {
  const beats = useBeatsStore((s) => s.beats);
  const error = useBeatsStore((s) => s.error);
  const dismissError = useBeatsStore((s) => s.dismissError);
  return (
    <div className="flex flex-col gap-2" data-testid="tempo-panel">
      <h3 className="px-2 text-xs font-semibold tracking-wider text-text-muted uppercase">Tempo</h3>
      {beats ? (
        <div className="flex items-baseline gap-2 px-2">
          <span className="tabular text-xl font-semibold" data-testid="bpm">
            {formatBpm(beats.bpm)}
          </span>
          <span className="text-xs text-text-muted">BPM · {beats.beats_per_bar} tempos/compasso · {beats.beats.length} batidas</span>
        </div>
      ) : (
        <p className="px-2 text-xs text-text-muted">Detecte as batidas para ver o andamento, os compassos e usar o metrônomo.</p>
      )}
      {beats?.edited && (
        <p className="px-2 text-[11px] text-text-muted">Grade corrigida (detectado: {formatBpm(beats.detected_bpm)} BPM).</p>
      )}
      <div className="px-2">
        <DetectButton />
      </div>
      {beats && <GridTools />}
      {beats && <MetronomeTools />}
      {error && (
        <button type="button" className="mx-2 text-left text-xs text-danger" title="Fechar" onClick={dismissError}>
          {error}
        </button>
      )}
    </div>
  );
}
