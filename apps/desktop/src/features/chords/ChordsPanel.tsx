// Studio side panel "Harmonia" (Phase 06): chord detection (lv-chordia, local), key and key
// changes, current/next chord, transposition of the names, navigation by chord and section, and
// the chord chart export (.txt, one cell per bar).

import { ChevronLeft, ChevronRight, ChevronsLeft, ChevronsRight, Download, LoaderCircle, Minus, Music2, Plus, Repeat } from "lucide-react";

import { audioEngine } from "../../audio/engineInstance";
import { Button } from "../../components/common/Button";
import { useBeatsStore } from "../../stores/beatsStore";
import { detectingChords, displayShift, useChordsStore } from "../../stores/chordsStore";
import { useStudioStore } from "../../stores/studioStore";
import { useEnginePosition, useEngineValue } from "../studio/useEngine";
import { chordSymbol, formatShift, keyAt, keyName, MAX_CHART_SHIFT, spellingAt } from "./chordNames";
import { chordStep, currentAndNext, indexAt, sectionStep } from "./chordNav";
import { formatTime } from "./chordChart";
import { LOW_CONFIDENCE, sectionColor } from "./chordDraw";

function DetectButton() {
  const status = useChordsStore((s) => s.status);
  const job = useChordsStore((s) => s.job);
  const analysis = useChordsStore((s) => s.analysis);
  const detect = useChordsStore((s) => s.detect);
  const busy = detectingChords({ status, job });
  if (analysis && !busy) return null;
  const progress = job?.progress;
  const label =
    status === "downloading"
      ? "Baixando modelo de acordes…"
      : busy
        ? `${job?.progress_label ?? "Analisando"}${progress != null ? ` ${Math.round(progress * 100)}%` : ""}…`
        : "Detectar acordes e tom";
  return (
    <div className="px-2">
      <Button compact icon={busy ? <LoaderCircle size={13} className="animate-spin" /> : <Music2 size={13} />}
        disabled={busy || status !== "idle"} onClick={() => void detect()}>
        {label}
      </Button>
    </div>
  );
}

function seekTo(time: number | null) {
  if (time !== null) audioEngine.seek(time);
}

export function ChordsPanel() {
  const analysis = useChordsStore((s) => s.analysis);
  const status = useChordsStore((s) => s.status);
  const error = useChordsStore((s) => s.error);
  const followPitch = useChordsStore((s) => s.followPitch);
  const chartShift = useChordsStore((s) => s.chartShift);
  const exportedTo = useChordsStore((s) => s.exportedTo);
  const { setFollowPitch, setChartShift, exportChart, dismissError } = useChordsStore.getState();
  const beats = useBeatsStore((s) => s.beats);
  const semitones = useEngineValue(["tempo", "load"], () => audioEngine.semitones);
  const position = useEnginePosition();
  const shift = displayShift({ followPitch, chartShift }, semitones);

  const { current, next } = analysis ? currentAndNext(analysis.chords, position) : { current: null, next: null };
  const name = (label: string, at: number) => (analysis ? chordSymbol(label, shift, spellingAt(analysis.keys, at, shift)) : "");
  const region = analysis ? keyAt(analysis.keys, position) : null;
  const sectionIndex = analysis ? indexAt(analysis.sections, position) : -1;
  const tool = "h-7 rounded-sm bg-surface-2 px-2 text-xs hover:bg-surface-2/70 disabled:opacity-40";

  return (
    <div className="flex flex-col gap-2" data-testid="chords-panel">
      <h3 className="px-2 text-xs font-semibold tracking-wider text-text-muted uppercase">Harmonia</h3>
      {!analysis && (
        <p className="px-2 text-xs text-text-muted">Detecte os acordes para ver a cifra sincronizada, o tom e as partes da música.</p>
      )}
      <DetectButton />
      {analysis && (
        <>
          <div className="flex items-baseline gap-2 px-2" data-testid="chord-key">
            <span className="text-xs text-text-muted">Tom</span>
            <span className="text-sm font-semibold">{analysis.key ? keyName(analysis.key, shift) : "—"}</span>
            {analysis.key && (
              <span className="text-[11px] text-text-muted" title="Quanto o tom escolhido supera o segundo colocado">
                confiança {Math.round(analysis.key.confidence * 100)}%
              </span>
            )}
          </div>
          {analysis.keys.length > 1 && (
            <ul className="flex flex-col gap-0.5 px-2 text-[11px] text-text-muted">
              {analysis.keys.map((k) => (
                <li key={k.start}>
                  <button type="button" className={`hover:text-text ${region?.start === k.start ? "text-text" : ""}`} onClick={() => audioEngine.seek(k.start)}>
                    {formatTime(k.start)} · {keyName(k, shift)}
                  </button>
                </li>
              ))}
            </ul>
          )}

          <div className="flex items-end gap-3 px-2" data-testid="chord-now">
            <span className={`tabular text-3xl font-semibold ${current && current.confidence < LOW_CONFIDENCE ? "opacity-50" : ""}`}
              title={current ? `Confiança ${Math.round(current.confidence * 100)}%` : "Sem acorde"}>
              {current ? name(current.label, current.start) : "—"}
            </span>
            <span className="pb-1 text-sm text-text-muted">
              depois: <span className="font-semibold text-text">{next ? name(next.label, next.start) : "—"}</span>
            </span>
          </div>

          <div className="flex flex-wrap items-center gap-1 px-2">
            <button type="button" className={tool} title="Seção anterior (Shift+,)" onClick={() => seekTo(sectionStep(analysis.sections, position, -1))}>
              <ChevronsLeft size={13} />
            </button>
            <button type="button" className={tool} title="Acorde anterior (,)" onClick={() => seekTo(chordStep(analysis.chords, position, -1))}>
              <ChevronLeft size={13} />
            </button>
            <button type="button" className={tool} title="Próximo acorde (.)" onClick={() => seekTo(chordStep(analysis.chords, position, 1))}>
              <ChevronRight size={13} />
            </button>
            <button type="button" className={tool} title="Próxima seção (Shift+.)" onClick={() => seekTo(sectionStep(analysis.sections, position, 1))}>
              <ChevronsRight size={13} />
            </button>
          </div>

          <div className="flex flex-col gap-1 px-2 text-xs">
            <label className="flex items-center gap-1.5">
              <input type="checkbox" className="accent-accent" checked={followPitch} onChange={(e) => setFollowPitch(e.target.checked)} />
              Acordes seguem o tom da reprodução {semitones !== 0 && followPitch ? `(${formatShift(semitones)})` : ""}
            </label>
            <div className="flex items-center gap-1">
              <span className="text-text-muted">Ajuste da cifra</span>
              <Button compact variant="ghost" aria-label="Baixar a cifra um semitom" disabled={chartShift <= -MAX_CHART_SHIFT}
                icon={<Minus size={12} />} onClick={() => setChartShift(chartShift - 1)} />
              <span className="tabular w-8 text-center" data-testid="chart-shift">{formatShift(chartShift)}</span>
              <Button compact variant="ghost" aria-label="Subir a cifra um semitom" disabled={chartShift >= MAX_CHART_SHIFT}
                icon={<Plus size={12} />} onClick={() => setChartShift(chartShift + 1)} />
            </div>
            <p className="text-[11px] text-text-muted">Só muda os nomes (ex.: capotraste); o som não muda.</p>
          </div>

          {analysis.sections.length > 0 && (
            <div className="flex flex-col gap-1 px-2">
              <span className="text-xs text-text-muted">Partes (letras iguais soam parecidas)</span>
              <div className="flex flex-wrap gap-1" data-testid="sections">
                {analysis.sections.map((section, i) => (
                  <button
                    key={section.start}
                    type="button"
                    className={`h-6 rounded-sm px-1.5 text-[11px] font-semibold ${i === sectionIndex ? "ring-1 ring-text" : ""}`}
                    style={{ backgroundColor: `rgba(${sectionColor(section.label)}, 0.35)` }}
                    title={`${section.label}: ${formatTime(section.start)}–${formatTime(section.end)} (clique: selecionar)`}
                    onClick={() => {
                      useStudioStore.getState().setSelection({ start: section.start, end: section.end });
                      audioEngine.seek(section.start);
                    }}
                  >
                    {section.label}
                  </button>
                ))}
              </div>
              {sectionIndex >= 0 && (
                <Button compact variant="ghost" icon={<Repeat size={12} />} title="Selecionar a parte atual e ligar o loop"
                  onClick={() => {
                    const section = analysis.sections[sectionIndex]!;
                    const studio = useStudioStore.getState();
                    studio.setSelection({ start: section.start, end: section.end });
                    if (!useStudioStore.getState().loopOn) studio.toggleLoop();
                  }}>
                  Repetir esta parte
                </Button>
              )}
            </div>
          )}

          <div className="flex flex-col gap-1 px-2">
            <Button compact icon={status === "exporting" ? <LoaderCircle size={13} className="animate-spin" /> : <Download size={13} />}
              disabled={!beats || status !== "idle"}
              title={beats ? "Salvar a cifra por compasso (.txt) com o tom e o andamento" : "Detecte as batidas (painel Tempo) para dividir em compassos"}
              onClick={() => void exportChart()}>
              Exportar cifra (.txt)
            </Button>
            {!beats && <p className="text-[11px] text-text-muted">A exportação usa os compassos: detecte as batidas no painel Tempo.</p>}
            {exportedTo && <p className="truncate text-[11px] text-text-muted" title={exportedTo}>Salvo em {exportedTo}</p>}
          </div>
          <p className="px-2 text-[11px] text-text-muted">
            Reconhecimento automático: confira de ouvido. Acordes esmaecidos têm baixa confiança.
          </p>
        </>
      )}
      {error && (
        <button type="button" className="mx-2 text-left text-xs text-danger" title="Fechar" onClick={dismissError}>
          {error}
        </button>
      )}
    </div>
  );
}
