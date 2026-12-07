import { AudioLines, BarChart3, LayoutDashboard, type LucideIcon, Settings, Split } from "lucide-react";
import { useEffect } from "react";

import { PhaseNotice } from "../components/common/PhaseNotice";
import { StatusDot } from "../components/common/StatusDot";
import { DashboardScreen } from "../features/dashboard/DashboardScreen";
import { FileDropOverlay, ImportStatusBar } from "../features/import/ImportControls";
import { SettingsScreen } from "../features/settings/SettingsScreen";
import { StudioScreen } from "../features/studio/StudioScreen";
import { useEngineStore } from "../stores/engineStore";
import { type ScreenId, useNavStore } from "../stores/navStore";

const NAV: { id: ScreenId; label: string; icon: LucideIcon; phase?: string }[] = [
  { id: "dashboard", label: "Dashboard", icon: LayoutDashboard },
  { id: "studio", label: "Music Studio", icon: AudioLines },
  { id: "separation", label: "Separação", icon: Split, phase: "F03" },
  { id: "analysis", label: "Análise", icon: BarChart3, phase: "F05" },
  { id: "settings", label: "Configurações", icon: Settings },
];

function Screen({ id }: { id: ScreenId }) {
  switch (id) {
    case "dashboard":
      return <DashboardScreen />;
    case "settings":
      return <SettingsScreen />;
    case "studio":
      return <StudioScreen />;
    case "separation":
      return (
        <PhaseNotice
          icon={Split}
          title="Separação de stems"
          phase="Fase 03"
          description="Separação local com Demucs na GPU (CUDA) ou CPU, com progresso real por segmento, cancelamento e cache."
          items={["Vocals, drums, bass, other", "Guitarra e piano (6 stems)", "Escolha de modelo", "Diagnóstico de hardware", "Fila de tarefas", "Cancelamento"]}
        />
      );
    case "analysis":
      return (
        <PhaseNotice
          icon={BarChart3}
          title="Análise musical"
          phase="Fases 05–06"
          description="BPM, batidas, metrônomo e count-in na Fase 05; acordes, tonalidade e estrutura na Fase 06. Estimativas sempre exibidas com grau de confiança."
          items={["BPM e batidas", "Metrônomo", "Count-in", "Acordes com timestamps", "Tonalidade", "Estrutura"]}
        />
      );
  }
}

export function App() {
  const screen = useNavStore((s) => s.screen);
  const setScreen = useNavStore((s) => s.go);
  const { status, health, refresh } = useEngineStore();

  useEffect(() => {
    void refresh();
    const timer = window.setInterval(() => void refresh(), status?.state === "ready" ? 10_000 : 1_000);
    return () => window.clearInterval(timer);
  }, [refresh, status?.state]);

  const engineReady = status?.state === "ready" && health !== null;

  return (
    <div className="flex h-full">
      <nav className="flex w-52 shrink-0 flex-col border-r border-border bg-surface">
        <div className="flex h-12 items-center gap-2 px-4">
          <div className="flex h-6 w-6 items-center justify-center rounded-sm bg-accent text-xs font-bold">ML</div>
          <span className="text-sm font-semibold tracking-tight">MusicalLab Studio</span>
        </div>
        <ul className="flex flex-col gap-0.5 px-2 pt-2">
          {NAV.map(({ id, label, icon: Icon, phase }) => (
            <li key={id}>
              <button
                type="button"
                onClick={() => setScreen(id)}
                aria-current={screen === id ? "page" : undefined}
                className={`flex h-8 w-full items-center gap-2.5 rounded-sm px-2 text-sm transition-colors ${
                  screen === id ? "bg-surface-2 text-text" : "text-text-muted hover:bg-surface-2 hover:text-text"
                }`}
              >
                <Icon size={15} />
                <span className="flex-1 text-left">{label}</span>
                {phase && <span className="text-[10px] text-text-muted">{phase}</span>}
              </button>
            </li>
          ))}
        </ul>
        <div className="mt-auto border-t border-border px-4 py-3">
          <StatusDot
            tone={engineReady ? "success" : status?.state === "starting" ? "warning" : "danger"}
            label={engineReady ? "Motor conectado" : status?.state === "starting" ? "Motor iniciando…" : "Motor indisponível"}
          />
        </div>
      </nav>
      <FileDropOverlay enabled={engineReady} />
      <main className="flex min-w-0 flex-1 flex-col overflow-hidden">
        {status?.state === "stopped" && status.error && (
          <div className="border-b border-border bg-surface-2 px-4 py-2 text-xs text-warning">{status.error}</div>
        )}
        <ImportStatusBar />
        <div className="min-h-0 flex-1">
          <Screen id={screen} />
        </div>
      </main>
    </div>
  );
}
