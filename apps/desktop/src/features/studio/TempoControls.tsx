import { Gauge, Minus, Music2, Plus, RotateCcw } from "lucide-react";
import { useState } from "react";

import { audioEngine } from "../../audio/engineInstance";
import { MAX_RATE, MAX_SEMITONES, MIN_RATE, MIN_SEMITONES } from "../../audio/stretch";
import { Button } from "../../components/common/Button";
import { errorMessage } from "../../lib/format";
import { useEngineValue } from "./useEngine";

export const RATE_STEP = 0.05;

/** "0,75×" */
export function formatRate(rate: number): string {
  return `${rate.toFixed(2).replace(".", ",")}×`;
}

/** "+3 st", "0 st", "−2 st" */
export function formatSemitones(semitones: number): string {
  if (semitones === 0) return "0 st";
  return `${semitones > 0 ? "+" : "−"}${Math.abs(semitones)} st`;
}

/** Rounds to the speed grid (avoids 0.7999999 after repeated steps). */
export function stepRate(rate: number, steps: number): number {
  const next = Math.round((rate + steps * RATE_STEP) / RATE_STEP) * RATE_STEP;
  return Math.min(Math.max(Number(next.toFixed(2)), MIN_RATE), MAX_RATE);
}

export function stepSemitones(semitones: number, steps: number): number {
  return Math.min(Math.max(Math.round(semitones + steps), MIN_SEMITONES), MAX_SEMITONES);
}

/** Speed and pitch (Phase 05): independent, applied in real time by the AudioEngine. */
export function TempoControls({ disabled }: { disabled: boolean }) {
  const rate = useEngineValue(["tempo", "load"], () => audioEngine.rate);
  const semitones = useEngineValue(["tempo", "load"], () => audioEngine.semitones);
  const [error, setError] = useState<string | null>(null);

  const apply = (nextRate: number, nextSemitones: number) => {
    setError(null);
    audioEngine.setTempo(nextRate, nextSemitones).catch((e: unknown) => setError(`Velocidade/tom indisponível: ${errorMessage(e)}`));
  };

  return (
    <div className="flex items-center gap-1" data-transport="tempo" title={error ?? undefined}>
      <Gauge size={14} className={error ? "text-danger" : "text-text-muted"} aria-hidden />
      <Button compact variant="ghost" aria-label="Diminuir velocidade" disabled={disabled || rate <= MIN_RATE}
        icon={<Minus size={12} />} onClick={() => apply(stepRate(rate, -1), semitones)} />
      <span className="tabular w-12 text-center text-xs" aria-label="Velocidade" data-tempo="rate">{formatRate(rate)}</span>
      <Button compact variant="ghost" aria-label="Aumentar velocidade" disabled={disabled || rate >= MAX_RATE}
        icon={<Plus size={12} />} onClick={() => apply(stepRate(rate, 1), semitones)} />
      <Music2 size={14} className="ml-1 text-text-muted" aria-hidden />
      <Button compact variant="ghost" aria-label="Baixar tom" disabled={disabled || semitones <= MIN_SEMITONES}
        icon={<Minus size={12} />} onClick={() => apply(rate, stepSemitones(semitones, -1))} />
      <span className="tabular w-11 text-center text-xs" aria-label="Tom" data-tempo="semitones">{formatSemitones(semitones)}</span>
      <Button compact variant="ghost" aria-label="Subir tom" disabled={disabled || semitones >= MAX_SEMITONES}
        icon={<Plus size={12} />} onClick={() => apply(rate, stepSemitones(semitones, 1))} />
      <Button compact variant="ghost" aria-label="Velocidade e tom originais" title="Voltar a 1,00× e 0 st"
        disabled={disabled || (rate === 1 && semitones === 0)} icon={<RotateCcw size={12} />} onClick={() => apply(1, 0)} />
    </div>
  );
}
