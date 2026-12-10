import type { AiModel, Separation } from "@musicallab/shared-types";
import { AudioLines, Cpu, Download, HardDrive, LoaderCircle, Split, Trash2, X } from "lucide-react";
import { useEffect, useMemo, useState } from "react";

import { formatClock } from "../../audio/transport";
import { Button } from "../../components/common/Button";
import { ConfirmDialog } from "../../components/common/ConfirmDialog";
import { Panel } from "../../components/common/Panel";
import { formatBytes } from "../../lib/format";
import { useEngineStore } from "../../stores/engineStore";
import { useNavStore } from "../../stores/navStore";
import { useProjectsStore } from "../../stores/projectsStore";
import { isActive, useSeparationStore } from "../../stores/separationStore";
import { deviceLabel, stemColor, stemLabel } from "./stems";

function ProgressBar({ value }: { value: number }) {
  return (
    <div className="h-1.5 flex-1 overflow-hidden rounded-full bg-surface-2">
      <div className="h-full bg-accent transition-[width]" style={{ width: `${(value * 100).toFixed(1)}%` }} />
    </div>
  );
}

function StemChips({ sources }: { sources: string[] }) {
  return (
    <div className="flex flex-wrap gap-1">
      {sources.map((s) => (
        <span key={s} className="rounded-sm border border-border px-1.5 py-0.5 text-[11px]" style={{ color: stemColor(s) }}>
          {stemLabel(s)}
        </span>
      ))}
    </div>
  );
}

function usedBy(kind: AiModel["kind"]): string {
  switch (kind) {
    case "beats":
      return "Usado no painel Tempo do Studio";
    case "chords":
      return "Usado no painel Harmonia do Studio";
    default:
      return "Acelera a separação e as análises com a placa NVIDIA";
  }
}

function ModelCard({ model }: { model: AiModel }) {
  const { downloads, download, cancelDownload, removeModel, loadModels } = useSeparationStore();
  const { restart, restarting } = useEngineStore();
  const [confirm, setConfirm] = useState(false);
  const job = downloads[model.id];
  const downloading = isActive(job);
  const runtime = model.kind === "runtime";
  return (
    <li className="flex flex-col gap-2 rounded-md border border-border bg-surface-2/40 p-3" data-model={model.id}>
      <div className="flex items-center gap-2">
        <span className="text-sm font-semibold">{model.name}</span>
        {model.recommended && <span className="rounded-sm bg-accent/20 px-1.5 text-[10px] text-accent">Recomendado</span>}
        <span className="ml-auto text-xs text-text-muted">{formatBytes(model.size_bytes)}</span>
      </div>
      <p className="text-xs text-text-muted">{model.description}</p>
      {model.kind !== "separation" ? (
        <span className="w-fit rounded-sm border border-border px-1.5 py-0.5 text-[11px] text-text-muted">
          {usedBy(model.kind)}
        </span>
      ) : (
        <StemChips sources={model.sources} />
      )}
      <div className="flex items-center gap-2 text-xs">
        {model.installed && runtime && model.active === false ? (
          <>
            <span className="text-warning">Instalada</span>
            <span className="text-text-muted">· vale depois de reiniciar o motor</span>
            <Button
              compact
              className="ml-auto"
              disabled={restarting}
              onClick={() => void restart().then(() => loadModels())}
            >
              {restarting ? "Reiniciando…" : "Reiniciar motor"}
            </Button>
            <Button compact variant="ghost" icon={<Trash2 size={12} />} onClick={() => setConfirm(true)}>
              Remover
            </Button>
          </>
        ) : model.installed ? (
          <>
            <span className="text-success">{runtime ? "Em uso" : "Instalado"}</span>
            <span className="text-text-muted">· versão {model.version} · {model.license}</span>
            <Button compact variant="ghost" className="ml-auto" icon={<Trash2 size={12} />} onClick={() => setConfirm(true)}>
              Remover
            </Button>
          </>
        ) : downloading ? (
          <>
            <ProgressBar value={job.progress ?? 0} />
            <span className="tabular w-10 text-right">{Math.round((job.progress ?? 0) * 100)}%</span>
            <Button compact variant="ghost" onClick={() => void cancelDownload(model.id)}>
              Cancelar
            </Button>
          </>
        ) : !model.available ? (
          <span className="text-text-muted" data-testid="model-unavailable">
            {model.unavailable_reason}
          </span>
        ) : (
          <>
            <span className="text-text-muted">Não instalado · {model.license}</span>
            <Button compact className="ml-auto" icon={<Download size={12} />} onClick={() => void download(model.id)}>
              Baixar
            </Button>
          </>
        )}
      </div>
      {downloading && <p className="text-[11px] text-text-muted">{job.progress_label ?? "Na fila"}</p>}
      {job?.status === "cancelled" && !model.installed && <p className="text-[11px] text-text-muted">Download cancelado.</p>}
      <ConfirmDialog
        open={confirm}
        title={`Remover ${model.name}?`}
        message={
          runtime
            ? "A aceleração GPU será apagada desta máquina (se estiver em uso, ao reiniciar o motor). O app volta a usar o processador."
            : "Os arquivos do modelo serão apagados desta máquina. Stems já separados continuam nos projetos. Para usar o modelo de novo será preciso baixá-lo outra vez."
        }
        confirmLabel="Remover"
        destructive
        onConfirm={() => {
          setConfirm(false);
          void removeModel(model.id);
        }}
        onCancel={() => setConfirm(false)}
      />
    </li>
  );
}

function SeparationRow({ separation, modelName }: { separation: Separation; modelName: string }) {
  const openProject = useNavStore((s) => s.openProject);
  const deleteSeparation = useSeparationStore((s) => s.deleteSeparation);
  const [confirm, setConfirm] = useState(false);
  return (
    <li className="flex items-center gap-3 rounded-sm px-2 py-1.5 text-xs hover:bg-surface-2">
      <Split size={13} className="text-text-muted" />
      <span className="font-medium">{modelName}</span>
      <span className="text-text-muted">
        {separation.stems.length} stems · {deviceLabel(separation.device)}
        {separation.device !== "cache" && ` · ${separation.processing_s.toFixed(1)} s`}
        {" · "}
        {new Date(separation.created_at).toLocaleString()}
      </span>
      <div className="ml-auto flex gap-1">
        <Button compact variant="ghost" icon={<AudioLines size={12} />} onClick={() => openProject(separation.project_id)}>
          Abrir no Studio
        </Button>
        <Button compact variant="ghost" icon={<Trash2 size={12} />} aria-label="Excluir separação" onClick={() => setConfirm(true)} />
      </div>
      <ConfirmDialog
        open={confirm}
        title="Excluir separação?"
        message="Os arquivos dos stems desta separação serão apagados. A música original do projeto não é alterada."
        confirmLabel="Excluir"
        destructive
        onConfirm={() => {
          setConfirm(false);
          void deleteSeparation(separation);
        }}
        onCancel={() => setConfirm(false)}
      />
    </li>
  );
}

export function SeparationScreen() {
  const engineReady = useEngineStore((s) => s.status?.state === "ready" && s.health !== null);
  const studioProjectId = useNavStore((s) => s.studioProjectId);
  const { items: projects, load: loadProjects } = useProjectsStore();
  const store = useSeparationStore();
  const { models, hardware, modelsError, separations, job, jobProjectId, error } = store;
  const [projectId, setProjectId] = useState<string | null>(studioProjectId);
  const [modelId, setModelId] = useState<string | null>(null);

  useEffect(() => {
    if (!engineReady) return;
    void store.loadModels();
    void loadProjects();
  }, [engineReady]);

  const withSong = useMemo(() => projects.filter((p) => p.original_filename), [projects]);
  const installed = models.filter((m) => m.installed && m.kind === "separation");
  const selectedProject = withSong.find((p) => p.id === projectId) ?? null;
  const selectedModel = installed.find((m) => m.id === modelId) ?? installed.find((m) => m.recommended) ?? installed[0] ?? null;
  const running = isActive(job);

  useEffect(() => {
    if (!projectId && withSong[0]) setProjectId(withSong[0].id);
  }, [projectId, withSong]);
  useEffect(() => {
    if (engineReady && selectedProject) void store.loadSeparations(selectedProject.id);
  }, [engineReady, selectedProject?.id]);

  const gpu = hardware?.gpus[0];
  const device = hardware
    ? hardware.torch.cuda_available
      ? `GPU: ${gpu?.name ?? "CUDA"}${gpu?.vram_total_mb ? ` (${(gpu.vram_total_mb / 1024).toFixed(0)} GB)` : ""}`
      : `CPU: ${hardware.cpu.model} (mais lento)`
    : "…";
  const modelName = (id: string) => models.find((m) => m.id === id)?.name ?? id;
  const projectSeparations = selectedProject ? (separations[selectedProject.id] ?? []) : [];

  return (
    <div className="flex h-full flex-col overflow-y-auto">
      <header className="flex h-12 shrink-0 items-center gap-3 border-b border-border px-4">
        <Split size={16} className="text-accent" />
        <h1 className="text-sm font-semibold">Separação de stems</h1>
        <span className="ml-auto flex items-center gap-1.5 text-xs text-text-muted">
          <Cpu size={13} /> {device}
        </span>
      </header>

      <div className="grid gap-4 p-4 xl:grid-cols-[minmax(0,1fr)_minmax(0,1fr)]">
        <Panel title="Separar uma música">
          <div className="flex flex-col gap-3 text-sm">
            {withSong.length === 0 ? (
              <p className="text-text-muted">Importe uma música primeiro (Music Studio ou arraste um arquivo para a janela).</p>
            ) : (
              <>
                <label className="flex flex-col gap-1">
                  <span className="text-xs text-text-muted">Música</span>
                  <select
                    className="h-8 rounded-sm border border-border bg-surface-2 px-2 text-sm"
                    value={selectedProject?.id ?? ""}
                    onChange={(e) => setProjectId(e.target.value)}
                    disabled={running}
                  >
                    {withSong.map((p) => (
                      <option key={p.id} value={p.id}>
                        {p.name} ({formatClock(p.duration_s ?? 0)})
                      </option>
                    ))}
                  </select>
                </label>
                <label className="flex flex-col gap-1">
                  <span className="text-xs text-text-muted">Modelo</span>
                  {installed.length === 0 ? (
                    <span className="text-xs text-warning">Nenhum modelo instalado. Baixe um modelo ao lado.</span>
                  ) : (
                    <select
                      className="h-8 rounded-sm border border-border bg-surface-2 px-2 text-sm"
                      value={selectedModel?.id ?? ""}
                      onChange={(e) => setModelId(e.target.value)}
                      disabled={running}
                    >
                      {installed.map((m) => (
                        <option key={m.id} value={m.id}>
                          {m.name} · {m.sources.length} stems
                        </option>
                      ))}
                    </select>
                  )}
                </label>
                {selectedModel && <StemChips sources={selectedModel.sources} />}
                <div className="flex items-center gap-2">
                  <Button
                    variant="primary"
                    icon={running ? <LoaderCircle size={14} className="animate-spin" /> : <Split size={14} />}
                    disabled={!engineReady || !selectedProject || !selectedModel || running}
                    onClick={() => selectedProject && selectedModel && void store.separate(selectedProject.id, selectedModel.id)}
                  >
                    {running ? "Separando…" : "Separar"}
                  </Button>
                  <span className="text-xs text-text-muted">Tudo roda nesta máquina; a música não sai do computador.</span>
                </div>
                {job && (
                  <div className="flex flex-col gap-1.5 rounded-sm border border-border p-2" role="status">
                    <div className="flex items-center gap-2 text-xs">
                      <span className="truncate font-medium">{projects.find((p) => p.id === jobProjectId)?.name}</span>
                      <ProgressBar value={job.progress ?? 0} />
                      <span className="tabular w-10 text-right">{Math.round((job.progress ?? 0) * 100)}%</span>
                      {running && (
                        <Button compact variant="ghost" icon={<X size={12} />} onClick={() => void store.cancel()}>
                          Cancelar
                        </Button>
                      )}
                    </div>
                    <span className="text-[11px] text-text-muted">
                      {job.status === "pending"
                        ? "Na fila (aguardando a GPU)"
                        : job.status === "cancelled"
                          ? "Separação cancelada."
                          : job.status === "completed"
                            ? "Separação concluída."
                            : (job.progress_label ?? "Preparando")}
                    </span>
                  </div>
                )}
                {error && (
                  <p className="text-xs text-danger" role="alert">
                    {error}
                  </p>
                )}
                {selectedProject && (
                  <div>
                    <h3 className="pb-1 text-xs font-semibold tracking-wider text-text-muted uppercase">Separações desta música</h3>
                    {projectSeparations.length === 0 ? (
                      <p className="text-xs text-text-muted">Nenhuma ainda.</p>
                    ) : (
                      <ul>
                        {projectSeparations.map((s) => (
                          <SeparationRow key={s.id} separation={s} modelName={modelName(s.model_id)} />
                        ))}
                      </ul>
                    )}
                  </div>
                )}
              </>
            )}
          </div>
        </Panel>

        <Panel title="Modelos">
          <div className="flex flex-col gap-3">
            <p className="flex items-start gap-1.5 text-xs text-text-muted">
              <HardDrive size={13} className="mt-0.5 shrink-0" />
              Os modelos são baixados uma única vez do servidor oficial de cada projeto, conferidos por SHA-256 e
              guardados nesta máquina. Nenhum áudio é enviado.
            </p>
            {modelsError && (
              <p className="text-xs text-danger" role="alert">
                {modelsError}
              </p>
            )}
            <ul className="flex flex-col gap-2">
              {models.map((m) => (
                <ModelCard key={m.id} model={m} />
              ))}
            </ul>
          </div>
        </Panel>
      </div>
    </div>
  );
}
