import type { Project } from "@musicallab/shared-types";
import { Check, FolderOpen, FolderPlus, Music, Pencil, Search, Trash2, X } from "lucide-react";
import { type FormEvent, useEffect, useMemo, useState } from "react";

import { formatClock } from "../../audio/transport";

import { Button } from "../../components/common/Button";
import { ConfirmDialog } from "../../components/common/ConfirmDialog";
import { Panel } from "../../components/common/Panel";
import { TextInput } from "../../components/common/TextInput";
import { ImportButton } from "../import/ImportControls";
import { formatDateTime } from "../../lib/format";
import { useNavStore } from "../../stores/navStore";
import { useProjectsStore } from "../../stores/projectsStore";

function ProjectRow({ project }: { project: Project }) {
  const rename = useProjectsStore((s) => s.rename);
  const remove = useProjectsStore((s) => s.remove);
  const openProject = useNavStore((s) => s.openProject);
  const [editing, setEditing] = useState(false);
  const [draft, setDraft] = useState(project.name);
  const [confirming, setConfirming] = useState(false);
  const [busy, setBusy] = useState(false);

  async function submitRename(event: FormEvent) {
    event.preventDefault();
    if (!draft.trim() || draft.trim() === project.name) {
      setEditing(false);
      return;
    }
    setBusy(true);
    if (await rename(project.id, draft)) setEditing(false);
    setBusy(false);
  }

  async function confirmDelete() {
    setBusy(true);
    await remove(project.id);
    setBusy(false);
    setConfirming(false);
  }

  return (
    <li className="group flex h-11 items-center gap-3 rounded-sm px-2 hover:bg-surface-2">
      {editing ? (
        <form className="flex flex-1 items-center gap-1" onSubmit={submitRename}>
          <TextInput
            className="flex-1"
            value={draft}
            maxLength={200}
            autoFocus
            aria-label="Novo nome do projeto"
            onChange={(e) => setDraft(e.target.value)}
            onKeyDown={(e) => e.key === "Escape" && setEditing(false)}
          />
          <Button compact variant="ghost" type="submit" disabled={busy} title="Salvar nome" icon={<Check size={14} />} />
          <Button compact variant="ghost" onClick={() => setEditing(false)} title="Cancelar" icon={<X size={14} />} />
        </form>
      ) : (
        <>
          <Music size={14} className={project.original_filename ? "shrink-0 text-accent" : "shrink-0 text-text-muted/40"} />
          <button
            type="button"
            className="min-w-0 flex-1 text-left"
            title="Abrir no Music Studio"
            onClick={() => openProject(project.id)}
          >
            <div className="truncate text-sm">{project.name}</div>
            <div className="tabular truncate text-xs text-text-muted">
              {project.original_filename
                ? `${project.format ?? ""} · ${formatClock(project.duration_s ?? 0)} · `
                : "Sem música · "}
              Atualizado {formatDateTime(project.updated_at)}
              {project.last_opened_at && ` · aberto ${formatDateTime(project.last_opened_at)}`}
            </div>
          </button>
          <div className="flex opacity-0 transition-opacity group-focus-within:opacity-100 group-hover:opacity-100">
            <Button
              compact
              variant="ghost"
              title="Abrir no Music Studio"
              aria-label={`Abrir ${project.name}`}
              icon={<FolderOpen size={14} />}
              onClick={() => openProject(project.id)}
            />
            <Button
              compact
              variant="ghost"
              title="Renomear"
              aria-label={`Renomear ${project.name}`}
              icon={<Pencil size={14} />}
              onClick={() => {
                setDraft(project.name);
                setEditing(true);
              }}
            />
            <Button
              compact
              variant="ghost"
              title="Excluir"
              aria-label={`Excluir ${project.name}`}
              icon={<Trash2 size={14} />}
              onClick={() => setConfirming(true)}
            />
          </div>
        </>
      )}
      <ConfirmDialog
        open={confirming}
        title="Excluir projeto?"
        message={`"${project.name}" será removido da biblioteca, com a cópia da música, a forma de onda e os marcadores. O arquivo original no seu computador não é afetado.`}
        confirmLabel="Excluir"
        destructive
        busy={busy}
        onConfirm={confirmDelete}
        onCancel={() => setConfirming(false)}
      />
    </li>
  );
}

export function ProjectsPanel({ disabled }: { disabled: boolean }) {
  const { items, query, loading, error, setQuery, load, create } = useProjectsStore();
  const [name, setName] = useState("");
  const [order, setOrder] = useState<"updated" | "opened">("updated");
  const sorted = useMemo(() => {
    if (order === "updated") return items;
    const opened = (p: Project) => (p.last_opened_at ? Date.parse(p.last_opened_at) : 0);
    return [...items].filter((p) => p.last_opened_at).sort((a, b) => opened(b) - opened(a));
  }, [items, order]);

  useEffect(() => {
    if (disabled) return;
    const handle = window.setTimeout(() => void load(), 150);
    return () => window.clearTimeout(handle);
  }, [query, disabled, load]);

  async function submit(event: FormEvent) {
    event.preventDefault();
    if (!name.trim()) return;
    if (await create(name)) setName("");
  }

  return (
    <Panel title="Biblioteca" className="h-full" actions={<ImportButton disabled={disabled} />}>
      <div className="flex h-full flex-col gap-3">
        <form className="flex gap-2" onSubmit={submit}>
          <TextInput
            className="flex-1"
            placeholder="Nome do novo projeto"
            value={name}
            maxLength={200}
            disabled={disabled}
            aria-label="Nome do novo projeto"
            onChange={(e) => setName(e.target.value)}
          />
          <Button type="submit" variant="primary" disabled={disabled || !name.trim()} icon={<FolderPlus size={14} />}>
            Criar projeto
          </Button>
        </form>
        <TextInput
          icon={<Search size={14} />}
          placeholder="Buscar projetos"
          value={query}
          disabled={disabled}
          aria-label="Buscar projetos"
          onChange={(e) => setQuery(e.target.value)}
        />
        <div className="flex gap-1" role="tablist" aria-label="Ordenação">
          {(
            [
              ["updated", "Atualizados"],
              ["opened", "Abertos recentemente"],
            ] as const
          ).map(([id, label]) => (
            <Button key={id} compact role="tab" aria-selected={order === id} variant={order === id ? "secondary" : "ghost"}
              onClick={() => setOrder(id)}>
              {label}
            </Button>
          ))}
        </div>
        {error && <p className="text-xs text-danger">{error}</p>}
        <ul className="-mx-2 min-h-0 flex-1 overflow-y-auto">
          {sorted.map((project) => (
            <ProjectRow key={project.id} project={project} />
          ))}
          {!loading && sorted.length === 0 && !error && (
            <li className="px-2 py-6 text-center text-xs text-text-muted">
              {query
                ? "Nenhum projeto encontrado."
                : order === "opened"
                  ? "Nenhum projeto aberto ainda."
                  : "Nenhum projeto ainda. Importe uma música ou crie um projeto."}
            </li>
          )}
        </ul>
      </div>
    </Panel>
  );
}
