// Studio side panel "Exportar" (ADR-022): the mix or the stems, as heard (mixer, speed, pitch),
// to WAV, FLAC, MP3 or M4A, the whole song or the loop. Rendered by the engine; "Salvar…" copies
// the files where the user chooses (native dialog).

import { CircleAlert, Download, FileAudio, LoaderCircle, Save, X } from "lucide-react";

import { audioEngine } from "../../audio/engineInstance";
import { formatClock } from "../../audio/transport";
import { Button } from "../../components/common/Button";
import { formatBytes } from "../../lib/format";
import { useExportStore } from "../../stores/exportStore";
import { useStudioStore } from "../../stores/studioStore";
import { stemLabel } from "../separation/stems";
import { useEngineValue } from "../studio/useEngine";
import { FORMATS, formatPeak, isLossless, tempoSummary } from "./exportPlan";

const SELECT = "h-7 rounded-sm border border-border bg-surface-2 px-1.5 text-xs disabled:opacity-40";

function Segmented<T extends string>({ value, options, onChange, disabled }: {
  value: T; options: { id: T; label: string; disabled?: boolean }[]; onChange: (v: T) => void; disabled?: boolean;
}) {
  return (
    <div className="flex rounded-sm border border-border bg-surface-2 p-0.5" role="radiogroup">
      {options.map((o) => (
        <button key={o.id} type="button" role="radio" aria-checked={value === o.id} disabled={disabled || o.disabled}
          onClick={() => onChange(o.id)}
          className={`h-6 flex-1 rounded-xs px-2 text-xs transition-colors disabled:opacity-40 ${
            value === o.id ? "bg-surface-3 font-medium text-text" : "text-text-muted hover:text-text"}`}>
          {o.label}
        </button>
      ))}
    </div>
  );
}

function Result() {
  const result = useExportStore((s) => s.result);
  const savedTo = useExportStore((s) => s.savedTo);
  const status = useExportStore((s) => s.status);
  const save = useExportStore((s) => s.save);
  if (!result) return null;
  const clipped = result.files.filter((f) => f.clipped_samples > 0);
  return (
    <div className="flex flex-col gap-2 rounded-sm border border-border bg-surface-2/50 p-2 text-xs" data-testid="export-result">
      <ul className="flex flex-col gap-1">
        {result.files.map((f) => (
          <li key={f.relative_path} className="flex items-center gap-1.5">
            <FileAudio size={12} className="shrink-0 text-text-muted" />
            <span className="min-w-0 flex-1 truncate" title={f.name}>{f.name}</span>
            <span className="tabular shrink-0 text-text-muted">{formatBytes(f.size_bytes)}</span>
          </li>
        ))}
      </ul>
      <p className="text-text-muted">
        {result.format_label}{result.bit_depth ? ` ${result.bit_depth} bits` : ""} · {(result.sample_rate / 1000).toFixed(1).replace(".", ",")} kHz ·{" "}
        {formatClock(result.duration_s)} · pico {formatPeak(Math.max(...result.files.map((f) => f.peak_dbfs ?? -Infinity)))}
      </p>
      {clipped.length > 0 && (
        <p className="flex gap-1 text-warning">
          <CircleAlert size={12} className="mt-px shrink-0" />
          Passa de 0 dBFS ({clipped.reduce((n, f) => n + f.clipped_samples, 0)} amostras cortadas). Abaixe os faders e exporte de novo.
        </p>
      )}
      {result.kind === "stems" && result.stems_level_db < 0 && (
        <p className="text-text-muted">
          Stems {formatPeak(result.stems_level_db).replace(" dBFS", " dB")} em relação à música, como na separação (evita distorção).
        </p>
      )}
      <Button compact variant="primary" icon={status === "saving" ? <LoaderCircle size={13} className="animate-spin" /> : <Save size={13} />}
        disabled={status !== "idle"} onClick={() => void save()}>
        {result.files.length > 1 ? "Salvar na pasta…" : "Salvar como…"}
      </Button>
      {savedTo && <p className="truncate text-success" title={savedTo}>Salvo em {savedTo}</p>}
    </div>
  );
}

export function ExportPanel() {
  const { kind, format, bitDepth, range, excludedStems, status, job, error } = useExportStore();
  const { setKind, setFormat, setBitDepth, setRange, toggleStem, start, cancel, dismissError } = useExportStore.getState();
  const separation = useStudioStore((s) => s.separation);
  const stemsReady = useStudioStore((s) => s.stemsStatus === "ready");
  const tempo = useEngineValue(["tempo", "load"], () => tempoSummary(audioEngine.rate, audioEngine.semitones));
  const loop = useEngineValue(["loop", "load"], () => audioEngine.loop);
  const stems = stemsReady ? (separation?.stems.map((s) => s.stem_name ?? "").filter(Boolean) ?? []) : [];
  const busy = status === "exporting";
  const progress = job?.progress;

  return (
    <div data-testid="export-panel">
      <h3 className="flex items-center gap-1.5 px-2 pb-2 text-xs font-semibold tracking-wider text-text-muted uppercase">
        <Download size={12} /> Exportar
      </h3>
      <div className="flex flex-col gap-2 px-2">
        <Segmented value={kind} onChange={setKind} disabled={busy}
          options={[{ id: "mix", label: "Mixagem" }, { id: "stems", label: "Stems", disabled: stems.length === 0 }]} />
        {kind === "stems" && stems.length > 0 && (
          <div className="flex flex-wrap gap-x-3 gap-y-1 text-xs">
            {stems.map((name) => (
              <label key={name} className="flex items-center gap-1">
                <input type="checkbox" className="accent-accent" disabled={busy}
                  checked={!excludedStems.includes(name)} onChange={() => toggleStem(name)} />
                {stemLabel(name)}
              </label>
            ))}
          </div>
        )}
        <div className="flex gap-1.5">
          <select aria-label="Formato" className={`${SELECT} min-w-0 flex-1`} value={format} disabled={busy}
            onChange={(e) => setFormat(e.target.value as typeof format)}>
            {FORMATS.map((f) => <option key={f.id} value={f.id}>{f.label}</option>)}
          </select>
          {isLossless(format) && (
            <select aria-label="Bits" className={SELECT} value={bitDepth} disabled={busy}
              onChange={(e) => setBitDepth(Number(e.target.value) as typeof bitDepth)}>
              <option value={24}>24 bits</option>
              <option value={16}>16 bits</option>
            </select>
          )}
        </div>
        <Segmented value={loop ? range : "song"} onChange={setRange} disabled={busy}
          options={[{ id: "song", label: "Música inteira" }, { id: "loop", label: "Trecho do loop", disabled: !loop }]} />
        <p className="text-xs text-text-muted">
          {kind === "mix" ? "Como você ouve: mixer atual" : "Stems sem fader e pan"}
          {tempo ? ` · ${tempo}` : " · velocidade e tom originais"}. O volume geral não entra.
        </p>
        <div className="flex gap-1.5">
          <Button compact data-testid="export-start" variant={busy ? "secondary" : "primary"} className="flex-1 justify-center"
            icon={busy ? <LoaderCircle size={13} className="animate-spin" /> : <Download size={13} />}
            disabled={status !== "idle"} onClick={() => void start()}>
            {busy ? `${job?.progress_label ?? "Exportando"}${progress != null ? ` ${Math.round(progress * 100)}%` : ""}…` : "Exportar"}
          </Button>
          {busy && <Button compact variant="ghost" icon={<X size={13} />} onClick={() => void cancel()} aria-label="Cancelar exportação" />}
        </div>
        {error && (
          <p className="flex items-start gap-1 text-xs text-danger">
            <span className="flex-1">{error}</span>
            <button type="button" className="text-text-muted hover:text-text" onClick={dismissError} aria-label="Fechar erro"><X size={12} /></button>
          </p>
        )}
        <Result />
      </div>
    </div>
  );
}
