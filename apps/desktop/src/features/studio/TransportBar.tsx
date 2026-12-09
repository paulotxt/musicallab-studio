import {
  Flag,
  Pause,
  Play,
  Repeat,
  SkipBack,
  SkipForward,
  Square,
  Volume2,
  VolumeX,
  ZoomIn,
  ZoomOut,
} from "lucide-react";

import { audioEngine } from "../../audio/engineInstance";
import { formatClock } from "../../audio/transport";
import { Button } from "../../components/common/Button";
import { useBeatsStore } from "../../stores/beatsStore";
import { MAX_ZOOM_LEVEL, useStudioStore } from "../../stores/studioStore";
import { TempoControls } from "./TempoControls";
import { useEnginePlaying, useEnginePosition, useEngineValue } from "./useEngine";

export const SKIP_SECONDS = 5;

function Clock() {
  const position = useEnginePosition();
  const duration = useEngineValue(["load"], () => audioEngine.duration);
  return (
    <div className="tabular min-w-36 font-mono text-sm" aria-label="Posição">
      <span>{formatClock(position)}</span>
      <span className="text-text-muted"> / {formatClock(duration)}</span>
    </div>
  );
}

export function TransportBar({ disabled }: { disabled: boolean }) {
  const playing = useEnginePlaying();
  const volume = useEngineValue(["volume"], () => audioEngine.volume);
  const muted = useEngineValue(["volume"], () => audioEngine.muted);
  const selection = useStudioStore((s) => s.selection);
  const loopOn = useStudioStore((s) => s.loopOn);
  const toggleLoop = useStudioStore((s) => s.toggleLoop);
  const addMarker = useStudioStore((s) => s.addMarker);
  const zoomLevel = useStudioStore((s) => s.zoomLevel);
  const setZoom = useStudioStore((s) => s.setZoom);

  return (
    <div className="flex h-12 shrink-0 items-center gap-2 border-t border-border bg-surface px-3">
      <Button compact variant="ghost" title="Parar (volta ao início)" aria-label="Parar" disabled={disabled}
        icon={<Square size={14} />} onClick={() => audioEngine.stop()} />
      <Button compact variant="ghost" title={`Voltar ${SKIP_SECONDS} s (←)`} aria-label="Voltar" disabled={disabled}
        icon={<SkipBack size={14} />} onClick={() => audioEngine.skip(-SKIP_SECONDS)} />
      <Button
        variant="primary"
        title="Reproduzir/pausar (Espaço)"
        aria-label={playing ? "Pausar" : "Reproduzir"}
        disabled={disabled}
        icon={playing ? <Pause size={15} /> : <Play size={15} />}
        onClick={() => void useBeatsStore.getState().togglePlay()}
      />
      <Button compact variant="ghost" title={`Avançar ${SKIP_SECONDS} s (→)`} aria-label="Avançar" disabled={disabled}
        icon={<SkipForward size={14} />} onClick={() => audioEngine.skip(SKIP_SECONDS)} />
      <div className="mx-2 h-6 w-px bg-border" />
      <Clock />
      <div className="mx-2 h-6 w-px bg-border" />
      <Button
        compact
        variant={loopOn ? "primary" : "ghost"}
        title={selection ? "Repetir seleção (L)" : "Arraste na forma de onda para selecionar um trecho"}
        aria-pressed={loopOn}
        data-transport="loop"
        disabled={disabled || !selection}
        icon={<Repeat size={14} />}
        onClick={toggleLoop}
      >
        Loop
      </Button>
      <Button compact variant="ghost" title="Adicionar marcador na posição atual (M)" disabled={disabled}
        icon={<Flag size={14} />} onClick={() => void addMarker(audioEngine.position)}>
        Marcador
      </Button>
      <div className="mx-2 h-6 w-px bg-border" />
      <TempoControls disabled={disabled} />

      <div className="ml-auto flex items-center gap-1">
        <Button compact variant="ghost" title="Diminuir zoom (-)" aria-label="Diminuir zoom" disabled={disabled || zoomLevel === 0}
          icon={<ZoomOut size={14} />} onClick={() => setZoom(zoomLevel - 1)} />
        <input
          type="range"
          min={0}
          max={MAX_ZOOM_LEVEL}
          step={1}
          value={zoomLevel}
          disabled={disabled}
          aria-label="Zoom da timeline"
          className="w-24 accent-accent"
          onChange={(e) => setZoom(Number(e.target.value))}
        />
        <Button compact variant="ghost" title="Aumentar zoom (+)" aria-label="Aumentar zoom" disabled={disabled || zoomLevel === MAX_ZOOM_LEVEL}
          icon={<ZoomIn size={14} />} onClick={() => setZoom(zoomLevel + 1)} />
        <div className="mx-2 h-6 w-px bg-border" />
        <Button compact variant="ghost" title={muted ? "Ativar som" : "Silenciar"} aria-label={muted ? "Ativar som" : "Silenciar"}
          icon={muted ? <VolumeX size={14} /> : <Volume2 size={14} />} onClick={() => audioEngine.setMuted(!muted)} />
        <input
          type="range"
          min={0}
          max={100}
          step={1}
          value={Math.round(volume * 100)}
          aria-label="Volume"
          className="w-24 accent-accent"
          onChange={(e) => audioEngine.setVolume(Number(e.target.value) / 100)}
        />
        <span className="tabular w-9 text-right text-xs text-text-muted">{Math.round(volume * 100)}%</span>
      </div>
    </div>
  );
}
