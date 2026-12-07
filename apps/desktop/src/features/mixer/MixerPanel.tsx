import { RotateCcw, SlidersVertical } from "lucide-react";
import { type CSSProperties, useEffect, useRef } from "react";

import { MASTER_METER } from "../../audio/AudioEngine";
import { audioEngine } from "../../audio/engineInstance";
import { Button } from "../../components/common/Button";
import { useStudioStore } from "../../stores/studioStore";
import { stemColor, stemLabel } from "../separation/stems";
import { useEngineValue } from "../studio/useEngine";
import { clearClip, registerMeter } from "./meters";
import {
  dbToGain,
  FADER_STEP_DB,
  formatDb,
  formatPan,
  gainToDb,
  isAudible,
  MASTER_MAX_DB,
  MAX_DB,
  MIN_DB,
  NEUTRAL_MIX,
  snapDb,
} from "./mix";

const VERTICAL: CSSProperties = { writingMode: "vertical-lr", direction: "rtl" };

function Meter({ name, label }: { name: string; label: string }) {
  const canvas = useRef<HTMLCanvasElement>(null);
  const led = useRef<HTMLButtonElement>(null);
  useEffect(() => (canvas.current ? registerMeter(name, canvas.current, led.current) : undefined), [name]);
  return (
    <div className="flex flex-col items-center gap-1">
      <button
        ref={led}
        type="button"
        data-meter-clip={name}
        data-clip="false"
        title="Clipping (clique para limpar)"
        aria-label={`Limpar indicador de clipping de ${label}`}
        className="h-2 w-5 rounded-[2px] bg-surface-3 data-[clip=true]:bg-danger"
        onClick={() => clearClip(name)}
      />
      <canvas ref={canvas} data-meter={name} className="h-36 w-3" aria-hidden="true" />
    </div>
  );
}

interface FaderProps {
  label: string;
  value: number;
  max: number;
  disabled?: boolean;
  onChange: (db: number) => void;
  onReset: () => void;
}

function Fader({ label, value, max, disabled, onChange, onReset }: FaderProps) {
  return (
    <input
      type="range"
      min={MIN_DB}
      max={max}
      step={FADER_STEP_DB}
      value={value}
      disabled={disabled}
      aria-label={`Volume ${label}`}
      aria-valuetext={`${formatDb(value)} dB`}
      title="Duplo clique: 0 dB"
      className="h-36 w-5 accent-accent"
      style={VERTICAL}
      onChange={(e) => onChange(Number(e.target.value))}
      onDoubleClick={onReset}
    />
  );
}

function StemStrip({ name }: { name: string }) {
  const mix = useStudioStore((s) => s.mix);
  const listen = useStudioStore((s) => s.listen);
  const { setChannelGain, setChannelPan, toggleMute, toggleSolo, resetChannel } = useStudioStore.getState();
  const channel = mix[name] ?? NEUTRAL_MIX;
  const label = stemLabel(name);
  const heard = listen === "stems" && isAudible(name, mix);
  return (
    <div
      className={`flex w-20 shrink-0 flex-col items-center gap-1.5 rounded-sm border border-border bg-surface px-1 py-2 ${
        heard ? "" : "opacity-60"
      }`}
      data-strip={name}
      data-audible={heard}
    >
      <span className="w-full truncate text-center text-xs font-semibold" style={{ color: stemColor(name) }}>
        {label}
      </span>
      <div className="flex items-end gap-1.5">
        <Meter name={name} label={label} />
        <Fader
          label={label}
          value={channel.gainDb}
          max={MAX_DB}
          onChange={(db) => setChannelGain(name, db)}
          onReset={() => setChannelGain(name, 0)}
        />
      </div>
      <span className="tabular text-[11px] text-text-muted" data-readout="gain">
        {formatDb(channel.gainDb)} dB
      </span>
      <input
        type="range"
        min={-100}
        max={100}
        step={1}
        value={Math.round(channel.pan * 100)}
        aria-label={`Pan ${label}`}
        aria-valuetext={formatPan(channel.pan)}
        title="Duplo clique: centro"
        className="w-16 accent-accent"
        onChange={(e) => setChannelPan(name, Number(e.target.value) / 100)}
        onDoubleClick={() => setChannelPan(name, 0)}
      />
      <span className="tabular text-[11px] text-text-muted" data-readout="pan">
        {formatPan(channel.pan)}
      </span>
      <div className="flex gap-1">
        <button
          type="button"
          aria-label={`Mudo ${label}`}
          aria-pressed={channel.muted}
          title="Mudo"
          className={`h-6 w-7 rounded-sm text-[11px] font-semibold ${
            channel.muted ? "bg-warning text-black" : "bg-surface-2 text-text-muted hover:text-text"
          }`}
          onClick={() => toggleMute(name)}
        >
          M
        </button>
        <button
          type="button"
          aria-label={`Solo ${label}`}
          aria-pressed={channel.soloed}
          title="Solo"
          className={`h-6 w-7 rounded-sm text-[11px] font-semibold ${
            channel.soloed ? "bg-accent text-white" : "bg-surface-2 text-text-muted hover:text-text"
          }`}
          onClick={() => toggleSolo(name)}
        >
          S
        </button>
      </div>
      <button
        type="button"
        className="text-[10px] text-text-muted hover:text-text"
        aria-label={`Restaurar ${label}`}
        onClick={() => resetChannel(name)}
      >
        restaurar
      </button>
    </div>
  );
}

function MasterStrip() {
  const volume = useEngineValue(["volume"], () => audioEngine.volume);
  const muted = useEngineValue(["volume"], () => audioEngine.muted);
  const db = snapDb(gainToDb(volume, MASTER_MAX_DB), MASTER_MAX_DB);
  return (
    <div className="flex w-20 shrink-0 flex-col items-center gap-1.5 rounded-sm border border-accent/40 bg-surface px-1 py-2" data-strip="master">
      <span className="text-xs font-semibold">Master</span>
      <div className="flex items-end gap-1.5">
        <Meter name={MASTER_METER} label="Master" />
        <Fader
          label="Master"
          value={db}
          max={MASTER_MAX_DB}
          onChange={(value) => audioEngine.setVolume(dbToGain(value))}
          onReset={() => audioEngine.setVolume(1)}
        />
      </div>
      <span className="tabular text-[11px] text-text-muted" data-readout="gain">
        {formatDb(db)} dB
      </span>
      <div className="h-[46px]" />
      <button
        type="button"
        aria-label="Mudo master"
        aria-pressed={muted}
        title="Mudo"
        className={`h-6 w-7 rounded-sm text-[11px] font-semibold ${
          muted ? "bg-warning text-black" : "bg-surface-2 text-text-muted hover:text-text"
        }`}
        onClick={() => audioEngine.setMuted(!muted)}
      >
        M
      </button>
    </div>
  );
}

/** Channel strips for the loaded stems plus the master (Phase 04). */
export function MixerPanel() {
  const separation = useStudioStore((s) => s.separation);
  const stemsStatus = useStudioStore((s) => s.stemsStatus);
  const listen = useStudioStore((s) => s.listen);
  const resetMix = useStudioStore((s) => s.resetMix);
  const names = stemsStatus === "ready" ? (separation?.stems.map((s) => s.stem_name ?? "").filter(Boolean) ?? []) : [];

  return (
    <section className="rounded-md border border-border bg-surface-2/40 p-2" data-testid="mixer" aria-label="Mixer">
      <header className="mb-2 flex items-center gap-2 px-1">
        <SlidersVertical size={13} className="text-text-muted" />
        <h2 className="text-xs font-semibold tracking-wider text-text-muted uppercase">Mixer</h2>
        {names.length > 0 && listen === "original" && (
          <span className="text-[11px] text-text-muted">Ouvindo o original — mexa num canal para ouvir os stems.</span>
        )}
        {names.length === 0 && (
          <span className="text-[11px] text-text-muted">Separe a música em stems para controlar cada instrumento.</span>
        )}
        <div className="ml-auto">
          <Button
            compact
            variant="ghost"
            icon={<RotateCcw size={12} />}
            disabled={names.length === 0}
            onClick={() => {
              void resetMix();
              clearClip();
            }}
          >
            Resetar mixer
          </Button>
        </div>
      </header>
      <div className="flex gap-2 overflow-x-auto pb-1">
        {names.map((name) => (
          <StemStrip key={name} name={name} />
        ))}
        <MasterStrip />
      </div>
    </section>
  );
}
