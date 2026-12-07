import { open } from "@tauri-apps/plugin-dialog";
import { getCurrentWebview } from "@tauri-apps/api/webview";
import { FileAudio, Upload, X } from "lucide-react";
import { useEffect, useState } from "react";

import { Button } from "../../components/common/Button";
import { isTauriRuntime } from "../../services/transport";
import { AUDIO_EXTENSIONS, useImportStore } from "../../stores/importStore";

/** Opens the native file dialog and imports the chosen file. */
export function ImportButton({
  projectId = null,
  disabled = false,
  label = "Importar música",
}: {
  projectId?: string | null;
  disabled?: boolean;
  label?: string;
}) {
  const start = useImportStore((s) => s.start);
  const busy = useImportStore((s) => s.busy);

  async function choose() {
    const selected = await open({
      multiple: false,
      directory: false,
      title: "Importar música",
      filters: [{ name: "Áudio", extensions: [...AUDIO_EXTENSIONS] }],
    });
    if (typeof selected === "string") await start(selected, projectId);
  }

  return (
    <Button
      variant="primary"
      icon={<Upload size={14} />}
      disabled={disabled || busy || !isTauriRuntime()}
      onClick={() => void choose()}
    >
      {label}
    </Button>
  );
}

/** Window-wide drag-and-drop of audio files (Tauri delivers real paths; the browser does not). */
export function FileDropOverlay({ enabled }: { enabled: boolean }) {
  const start = useImportStore((s) => s.start);
  const [over, setOver] = useState(false);

  useEffect(() => {
    if (!isTauriRuntime()) return;
    let unlisten: (() => void) | null = null;
    let disposed = false;
    void getCurrentWebview()
      .onDragDropEvent((event) => {
        const payload = event.payload;
        if (payload.type === "enter" || payload.type === "over") setOver(true);
        else if (payload.type === "leave") setOver(false);
        else if (payload.type === "drop") {
          setOver(false);
          const first = payload.paths[0];
          if (enabled && first) void start(first);
        }
      })
      .then((off) => {
        if (disposed) off();
        else unlisten = off;
      });
    return () => {
      disposed = true;
      unlisten?.();
    };
  }, [enabled, start]);

  if (!over) return null;
  return (
    <div className="pointer-events-none fixed inset-0 z-40 flex items-center justify-center bg-bg/80">
      <div className="flex flex-col items-center gap-2 rounded-lg border-2 border-dashed border-accent px-12 py-10">
        <FileAudio size={32} className="text-accent" />
        <p className="text-sm">{enabled ? "Solte para importar a música" : "Motor indisponível"}</p>
        <p className="text-xs text-text-muted">{AUDIO_EXTENSIONS.map((e) => e.toUpperCase()).join(" · ")}</p>
      </div>
    </div>
  );
}

/** Progress of the running import (real job progress from the engine) and its errors. */
export function ImportStatusBar() {
  const { job, fileName, error, busy, cancel, dismiss } = useImportStore();
  if (!job && !error) return null;
  const progress = job?.progress ?? 0;
  const cancellable = busy && job !== null && job.status !== "cancelled";
  return (
    <div className="flex items-center gap-3 border-b border-border bg-surface px-4 py-2 text-xs" role="status">
      <FileAudio size={14} className="shrink-0 text-text-muted" />
      <span className="max-w-64 truncate" title={fileName ?? undefined}>
        {fileName}
      </span>
      {job && !error && (
        <>
          <div className="h-1.5 w-48 overflow-hidden rounded-full bg-surface-2">
            <div className="h-full bg-accent transition-[width]" style={{ width: `${(progress * 100).toFixed(1)}%` }} />
          </div>
          <span className="tabular w-10 text-right">{Math.round(progress * 100)}%</span>
          <span className="text-text-muted">
            {job.status === "cancelled" ? "Cancelada" : (job.progress_label ?? "Na fila")}
          </span>
        </>
      )}
      {error && <span className="text-danger">{error}</span>}
      <div className="ml-auto">
        {cancellable ? (
          <Button compact variant="ghost" onClick={() => void cancel()}>
            Cancelar
          </Button>
        ) : (
          <Button compact variant="ghost" title="Fechar" aria-label="Fechar aviso" icon={<X size={13} />} onClick={dismiss} />
        )}
      </div>
    </div>
  );
}
