import type { Storage } from "@musicallab/shared-types";
import { RotateCcw } from "lucide-react";
import { useEffect, useState } from "react";

import { Button } from "../../components/common/Button";
import { Panel } from "../../components/common/Panel";
import { StatusDot } from "../../components/common/StatusDot";
import { errorMessage, formatBytes, formatUptime } from "../../lib/format";
import { api } from "../../services/api";
import { useEngineStore } from "../../stores/engineStore";
import { ProjectsPanel } from "../library/ProjectsPanel";

function Row({ label, value }: { label: string; value: string }) {
  return (
    <div className="flex justify-between gap-4 py-1 text-sm">
      <span className="text-text-muted">{label}</span>
      <span className="tabular truncate text-right" title={value}>
        {value}
      </span>
    </div>
  );
}

function EnginePanel() {
  const { status, health, healthError, restarting, restart, refresh } = useEngineStore();
  const ready = status?.state === "ready" && health !== null;
  return (
    <Panel
      title="Motor local"
      actions={
        <Button
          compact
          variant="ghost"
          icon={<RotateCcw size={13} />}
          disabled={restarting || status === null || status.state === "stopped"}
          onClick={() => void restart().then(refresh)}
        >
          Reiniciar
        </Button>
      }
    >
      <StatusDot
        tone={ready ? "success" : status?.state === "starting" ? "warning" : "danger"}
        label={ready ? "Conectado" : status?.state === "starting" ? "Iniciando…" : "Indisponível"}
      />
      <div className="mt-3">
        <Row label="Versão" value={health?.version ?? status?.version ?? "—"} />
        <Row label="Banco de dados" value={health ? (health.database === "ok" ? "OK" : "Erro") : "—"} />
        <Row label="Ativo há" value={health ? formatUptime(health.uptime_s) : "—"} />
        <Row label="PID" value={status?.pid?.toString() ?? "—"} />
      </div>
      {healthError && <p className="mt-2 text-xs text-danger">{healthError}</p>}
    </Panel>
  );
}

function StoragePanel({ enabled }: { enabled: boolean }) {
  const [storage, setStorage] = useState<Storage | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (!enabled) return;
    api.storage().then(setStorage, (e: unknown) => setError(errorMessage(e)));
  }, [enabled]);

  const usedPct = storage ? 100 - (storage.disk_free_bytes / storage.disk_total_bytes) * 100 : 0;
  return (
    <Panel title="Armazenamento">
      {storage ? (
        <>
          <div className="h-1.5 overflow-hidden rounded-full bg-surface-2">
            <div className="h-full bg-accent" style={{ width: `${usedPct.toFixed(1)}%` }} />
          </div>
          <div className="mt-3">
            <Row label="Livre no disco" value={formatBytes(storage.disk_free_bytes)} />
            <Row label="Projetos e banco" value={formatBytes(storage.app_data_bytes)} />
            <Row label="Cache da interface" value={formatBytes(storage.webview_cache_bytes)} />
            <Row label="Pasta de dados" value={storage.data_dir} />
          </div>
        </>
      ) : (
        <p className="text-xs text-text-muted">{error ?? (enabled ? "Carregando…" : "Motor indisponível.")}</p>
      )}
    </Panel>
  );
}

export function DashboardScreen() {
  const ready = useEngineStore((s) => s.status?.state === "ready" && s.health !== null);
  return (
    <div className="grid h-full grid-cols-[minmax(0,1fr)_320px] gap-4 p-4">
      <ProjectsPanel disabled={!ready} />
      <div className="flex flex-col gap-4">
        <EnginePanel />
        <StoragePanel enabled={ready} />
        <p className="px-1 text-xs text-text-muted">
          Formatos: MP3, WAV, FLAC, M4A, AAC e OGG. O arquivo original nunca é alterado: o app trabalha com uma
          cópia verificada por SHA-256. Todo processamento acontece neste computador; nenhum áudio é enviado para
          servidores.
        </p>
      </div>
    </div>
  );
}
