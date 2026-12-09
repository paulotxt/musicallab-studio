import type { HardwareReport } from "@musicallab/shared-types";
import { Cpu, RefreshCw } from "lucide-react";
import { useCallback, useEffect, useState } from "react";

import { Button } from "../../components/common/Button";
import { Panel } from "../../components/common/Panel";
import { StatusDot } from "../../components/common/StatusDot";
import { errorMessage, formatBytes } from "../../lib/format";
import { api } from "../../services/api";
import { useEngineStore } from "../../stores/engineStore";

const DEVICE_LABEL = { cuda: "GPU NVIDIA (CUDA)", mps: "Apple Silicon (MPS)", cpu: "CPU" } as const;

function Row({ label, value }: { label: string; value: string }) {
  return (
    <div className="grid grid-cols-[160px_1fr] gap-4 py-1 text-sm">
      <span className="text-text-muted">{label}</span>
      <span className="tabular break-words">{value}</span>
    </div>
  );
}

function HardwarePanel({ enabled }: { enabled: boolean }) {
  const [report, setReport] = useState<HardwareReport | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);

  const load = useCallback(async () => {
    setLoading(true);
    try {
      setReport(await api.hardware());
      setError(null);
    } catch (e) {
      setError(errorMessage(e));
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    if (enabled) void load();
  }, [enabled, load]);

  return (
    <Panel
      title="Diagnóstico de hardware"
      actions={
        <Button compact variant="ghost" icon={<RefreshCw size={13} />} disabled={!enabled || loading} onClick={() => void load()}>
          {loading ? "Analisando…" : "Analisar novamente"}
        </Button>
      }
    >
      {error && <p className="text-xs text-danger">{error}</p>}
      {!report && !error && <p className="text-xs text-text-muted">{enabled ? "Analisando o hardware…" : "Motor indisponível."}</p>}
      {report && (
        <div>
          <div className="mb-3 flex items-center gap-2">
            <Cpu size={14} className="text-accent" />
            <span className="text-sm">
              Dispositivo selecionado para IA: <strong>{DEVICE_LABEL[report.selected_device]}</strong>
            </span>
          </div>
          <Row label="Sistema" value={`${report.os.system} ${report.os.release} (${report.os.version}, ${report.os.machine})`} />
          <Row
            label="Processador"
            value={`${report.cpu.model} · ${report.cpu.physical_cores ?? "?"} núcleos / ${report.cpu.logical_cores ?? "?"} threads`}
          />
          <Row
            label="Memória RAM"
            value={`${formatBytes(report.memory.total_bytes)} (${formatBytes(report.memory.available_bytes)} livres)`}
          />
          {report.gpus.length === 0 && <Row label="GPU" value="Nenhuma GPU NVIDIA detectada" />}
          {report.gpus.map((gpu, i) => (
            <Row
              key={`${gpu.name}-${i}`}
              label={`GPU ${i + 1}`}
              value={`${gpu.name} · ${gpu.vram_total_mb ?? "?"} MB VRAM (${gpu.vram_free_mb ?? "?"} MB livres) · driver ${
                gpu.driver_version ?? "?"
              } · compute ${gpu.compute_capability ?? "?"}`}
            />
          ))}
          <Row
            label="PyTorch"
            value={
              report.torch.installed
                ? `${report.torch.version} · CUDA build ${report.torch.cuda_build ?? "nenhum"}`
                : "Não instalado"
            }
          />
          <div className="grid grid-cols-[160px_1fr] gap-4 py-1">
            <span className="text-sm text-text-muted">Aceleração</span>
            <div className="flex gap-4">
              <StatusDot tone={report.torch.cuda_functional ? "success" : "muted"} label={`CUDA ${report.torch.cuda_functional ? "funcional" : "indisponível"}`} />
              <StatusDot tone={report.torch.mps_available ? "success" : "muted"} label={`MPS ${report.torch.mps_available ? "funcional" : "indisponível"}`} />
            </div>
          </div>
          {report.torch.error && <Row label="Erro do PyTorch" value={report.torch.error} />}
          <Row label="Disco de dados" value={`${formatBytes(report.disk.free_bytes)} livres de ${formatBytes(report.disk.total_bytes)}`} />
        </div>
      )}
    </Panel>
  );
}

const UPCOMING = [
  ["Escolha do dispositivo de saída de áudio", "Fase 04"],
  ["Modelos de IA", "Fase 03"],
  ["Desempenho (perfis)", "Fase 03"],
  ["Exportação", "Fase 03"],
  ["Atalhos personalizáveis (os padrão já funcionam no Studio)", "Sem fase definida"],
] as const;

export function SettingsScreen() {
  const status = useEngineStore((s) => s.status);
  const ready = status?.state === "ready";
  return (
    <div className="grid h-full grid-cols-[minmax(0,1fr)_380px] gap-4 overflow-y-auto p-4">
      <HardwarePanel enabled={ready} />
      <div className="flex flex-col gap-4">
        <Panel title="Dados e logs">
          <Row label="Pasta de dados" value={status?.data_dir ?? "—"} />
          <p className="mt-2 text-xs text-text-muted">Os logs ficam em &lt;pasta de dados&gt;\logs (engine.log e app.log).</p>
        </Panel>
        <Panel title="Outras seções">
          <ul className="flex flex-col gap-1.5 text-sm">
            {UPCOMING.map(([label, phase]) => (
              <li key={label} className="flex items-baseline justify-between gap-3">
                <span className="text-text-muted">{label}</span>
                <span className="shrink-0 text-xs whitespace-nowrap text-warning">Não implementado · {phase}</span>
              </li>
            ))}
          </ul>
        </Panel>
      </div>
    </div>
  );
}
