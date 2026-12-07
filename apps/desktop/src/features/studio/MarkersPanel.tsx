import type { Marker } from "@musicallab/shared-types";
import { Flag, Pencil, Trash2 } from "lucide-react";
import { type FormEvent, useState } from "react";

import { audioEngine } from "../../audio/engineInstance";
import { formatClock } from "../../audio/transport";
import { Button } from "../../components/common/Button";
import { TextInput } from "../../components/common/TextInput";
import { useStudioStore } from "../../stores/studioStore";

function MarkerRow({ marker }: { marker: Marker }) {
  const updateMarker = useStudioStore((s) => s.updateMarker);
  const removeMarker = useStudioStore((s) => s.removeMarker);
  const [editing, setEditing] = useState(false);
  const [draft, setDraft] = useState(marker.label);

  function submit(event: FormEvent) {
    event.preventDefault();
    const label = draft.trim();
    if (label && label !== marker.label) void updateMarker(marker.id, { label });
    setEditing(false);
  }

  return (
    <li className="group flex h-9 items-center gap-2 rounded-sm px-2 hover:bg-surface-2">
      <Flag size={12} className="shrink-0 text-warning" />
      {editing ? (
        <form className="flex-1" onSubmit={submit}>
          <TextInput
            value={draft}
            maxLength={80}
            autoFocus
            aria-label="Nome do marcador"
            onChange={(e) => setDraft(e.target.value)}
            onBlur={submit}
            onKeyDown={(e) => e.key === "Escape" && setEditing(false)}
          />
        </form>
      ) : (
        <button
          type="button"
          className="min-w-0 flex-1 truncate text-left text-sm"
          title="Ir para o marcador"
          onClick={() => audioEngine.seek(marker.time_s)}
        >
          {marker.label}
        </button>
      )}
      <span className="tabular font-mono text-xs text-text-muted">{formatClock(marker.time_s)}</span>
      <div className="flex opacity-0 group-focus-within:opacity-100 group-hover:opacity-100">
        <Button compact variant="ghost" title="Renomear" aria-label={`Renomear ${marker.label}`} icon={<Pencil size={12} />}
          onClick={() => {
            setDraft(marker.label);
            setEditing(true);
          }} />
        <Button compact variant="ghost" title="Excluir" aria-label={`Excluir ${marker.label}`} icon={<Trash2 size={12} />}
          onClick={() => void removeMarker(marker.id)} />
      </div>
    </li>
  );
}

export function MarkersPanel() {
  const markers = useStudioStore((s) => s.markers);
  return (
    <div className="flex min-h-0 flex-col">
      <h3 className="px-2 pb-2 text-xs font-semibold tracking-wider text-text-muted uppercase">Marcadores</h3>
      <ul className="min-h-0 flex-1 overflow-y-auto">
        {markers.map((m) => (
          <MarkerRow key={m.id} marker={m} />
        ))}
        {markers.length === 0 && (
          <li className="px-2 py-3 text-xs text-text-muted">Nenhum marcador. Pressione M durante a reprodução.</li>
        )}
      </ul>
    </div>
  );
}
