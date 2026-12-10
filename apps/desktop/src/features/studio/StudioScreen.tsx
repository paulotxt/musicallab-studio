import { AudioLines, FolderOpen, Keyboard, LoaderCircle, X } from "lucide-react";
import { useEffect } from "react";

import { audioEngine } from "../../audio/engineInstance";
import { formatClock } from "../../audio/transport";
import { Button } from "../../components/common/Button";
import { formatBytes } from "../../lib/format";
import { useEngineStore } from "../../stores/engineStore";
import { useNavStore } from "../../stores/navStore";
import { useProjectsStore } from "../../stores/projectsStore";
import { useBeatsStore } from "../../stores/beatsStore";
import { useChordsStore } from "../../stores/chordsStore";
import { useExportStore } from "../../stores/exportStore";
import { useSeparationStore } from "../../stores/separationStore";
import { useStudioStore } from "../../stores/studioStore";
import { ChordsPanel } from "../chords/ChordsPanel";
import { ChordStrip } from "../chords/ChordStrip";
import { ExportPanel } from "../export/ExportPanel";
import { ImportButton } from "../import/ImportControls";
import { BeatStrip } from "../tempo/BeatStrip";
import { TempoPanel } from "../tempo/TempoPanel";
import { MixerPanel } from "../mixer/MixerPanel";
import { MarkersPanel } from "./MarkersPanel";
import { SHORTCUTS, useStudioShortcuts } from "./shortcuts";
import { StemLanes } from "./StemLanes";
import { StemsPanel } from "./StemsPanel";
import { TransportBar } from "./TransportBar";
import { Waveform } from "./Waveform";

function EmptyStudio({ engineReady }: { engineReady: boolean }) {
  const { items, load } = useProjectsStore();
  const openProject = useNavStore((s) => s.openProject);
  useEffect(() => {
    if (engineReady) void load();
  }, [engineReady, load]);
  const withSong = items.filter((p) => p.original_filename);
  return (
    <div className="flex h-full flex-col items-center justify-center gap-6 p-8">
      <AudioLines size={36} className="text-text-muted" />
      <div className="text-center">
        <h2 className="text-lg font-semibold">Nenhuma música aberta</h2>
        <p className="mt-1 text-sm text-text-muted">Importe um arquivo (ou arraste para a janela) ou abra um projeto.</p>
      </div>
      <ImportButton disabled={!engineReady} />
      {withSong.length > 0 && (
        <ul className="w-full max-w-md rounded-md border border-border bg-surface p-1">
          {withSong.slice(0, 8).map((p) => (
            <li key={p.id}>
              <button
                type="button"
                className="flex h-9 w-full items-center gap-2 rounded-sm px-2 text-left text-sm hover:bg-surface-2"
                onClick={() => openProject(p.id)}
              >
                <FolderOpen size={14} className="text-text-muted" />
                <span className="flex-1 truncate">{p.name}</span>
                <span className="tabular text-xs text-text-muted">
                  {p.format} · {formatClock(p.duration_s ?? 0)}
                </span>
              </button>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}

function TrackInfo() {
  const track = useStudioStore((s) => s.track);
  if (!track) return null;
  const rows: [string, string][] = [
    ["Arquivo", track.original_filename ?? "—"],
    ["Formato", `${track.format ?? "—"} (${track.codec ?? "—"})`],
    ["Taxa", track.sample_rate ? `${(track.sample_rate / 1000).toFixed(1)} kHz` : "—"],
    ["Canais", track.channels?.toString() ?? "—"],
    ["Duração", formatClock(track.duration_s ?? 0)],
    ["Tamanho", track.size_bytes ? formatBytes(track.size_bytes) : "—"],
    ["Reprodução", track.playback_relative_path ? "Cópia FLAC (codec convertido)" : "Arquivo original"],
    ["SHA-256", track.sha256 ? `${track.sha256.slice(0, 16)}…` : "—"],
  ];
  return (
    <dl className="grid grid-cols-[auto_minmax(0,1fr)] gap-x-3 gap-y-1 px-2 text-xs">
      {rows.map(([k, v]) => (
        <div key={k} className="contents">
          <dt className="text-text-muted">{k}</dt>
          <dd className="truncate" title={k === "SHA-256" ? (track.sha256 ?? "") : v}>
            {v}
          </dd>
        </div>
      ))}
    </dl>
  );
}

export function StudioScreen() {
  const projectId = useNavStore((s) => s.studioProjectId);
  const closeProject = useNavStore((s) => s.closeProject);
  const engineReady = useEngineStore((s) => s.status?.state === "ready" && s.health !== null);
  const { status, loadingLabel, error, project, open, reset, syncLoopFromEngine } = useStudioStore();

  useEffect(() => {
    if (!engineReady) return;
    if (projectId && projectId !== useStudioStore.getState().project?.id) void open(projectId);
    if (!projectId) reset();
  }, [projectId, engineReady, open, reset]);

  useEffect(() => audioEngine.on("loop", syncLoopFromEngine), [syncLoopFromEngine]);
  useEffect(() => {
    if (engineReady && useSeparationStore.getState().models.length === 0) void useSeparationStore.getState().loadModels();
  }, [engineReady]);
  const readyProjectId = status === "ready" ? (project?.id ?? null) : null;
  useEffect(() => {
    useExportStore.getState().reset(readyProjectId);
    if (readyProjectId) {
      void useBeatsStore.getState().load(readyProjectId);
      void useChordsStore.getState().load(readyProjectId);
    } else {
      useBeatsStore.getState().clear();
      useChordsStore.getState().clear();
    }
  }, [readyProjectId]);
  useStudioShortcuts(status === "ready");

  if (!projectId || status === "empty") return <EmptyStudio engineReady={engineReady} />;

  return (
    <div className="flex h-full flex-col">
      <header className="flex h-12 shrink-0 items-center gap-3 border-b border-border px-4">
        <AudioLines size={16} className="text-accent" />
        <h1 className="truncate text-sm font-semibold">{project?.name ?? "…"}</h1>
        <div className="ml-auto">
          <Button compact variant="ghost" icon={<X size={13} />} onClick={() => {
            audioEngine.pause();
            void useStudioStore.getState().flushMix();
            closeProject();
          }}>
            Fechar
          </Button>
        </div>
      </header>

      <div className="flex min-h-0 flex-1">
        {/* safe centering: when the mixer makes the column taller than the window, nothing overflows upward out of reach */}
        <section className="flex min-w-0 flex-1 flex-col justify-center-safe gap-3 overflow-y-auto p-4">
          {status === "loading" && (
            <div className="flex items-center justify-center gap-2 text-sm text-text-muted">
              <LoaderCircle size={16} className="animate-spin" /> {loadingLabel}…
            </div>
          )}
          {status === "error" && <p className="text-center text-sm text-danger">{error}</p>}
          {status === "no-audio" && project && (
            <div className="flex flex-col items-center gap-3">
              <p className="text-sm text-text-muted">Este projeto ainda não tem música.</p>
              <ImportButton projectId={project.id} disabled={!engineReady} />
            </div>
          )}
          {status === "ready" && (
            <div className="rounded-md border border-border bg-surface p-2">
              <Waveform />
              <BeatStrip />
              <ChordStrip />
              <StemLanes />
            </div>
          )}
          {status === "ready" && error && <p className="text-xs text-danger">{error}</p>}
          {status === "ready" && (
            <p className="text-xs text-text-muted">
              Clique para posicionar · arraste para selecionar um trecho (loop) · arraste um marcador para movê-lo.
            </p>
          )}
          {status === "ready" && <MixerPanel />}
        </section>
        {/* *:shrink-0: in short windows the panels scroll instead of being squeezed to nothing */}
        <aside className="flex w-72 shrink-0 flex-col gap-4 overflow-y-auto border-l border-border py-3 *:shrink-0">
          {status === "ready" && <StemsPanel />}
          {status === "ready" && <TempoPanel />}
          {status === "ready" && <ChordsPanel />}
          {status === "ready" && <ExportPanel />}
          <MarkersPanel />
          <div>
            <h3 className="px-2 pb-2 text-xs font-semibold tracking-wider text-text-muted uppercase">Arquivo</h3>
            <TrackInfo />
          </div>
          <div>
            <h3 className="flex items-center gap-1.5 px-2 pb-2 text-xs font-semibold tracking-wider text-text-muted uppercase">
              <Keyboard size={12} /> Atalhos
            </h3>
            <dl className="grid grid-cols-[auto_minmax(0,1fr)] gap-x-3 gap-y-1 px-2 text-xs">
              {SHORTCUTS.map((s) => (
                <div key={s.keys} className="contents">
                  <dt className="font-mono text-text-muted">{s.keys}</dt>
                  <dd>{s.action}</dd>
                </div>
              ))}
            </dl>
          </div>
        </aside>
      </div>

      <TransportBar disabled={status !== "ready"} />
    </div>
  );
}
