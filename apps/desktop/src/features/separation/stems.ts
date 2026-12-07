// Display names and colors of Demucs stems (engine names are English ids).

const STEMS: Record<string, { label: string; color: string }> = {
  vocals: { label: "Voz", color: "#f472b6" },
  drums: { label: "Bateria", color: "#f59e0b" },
  bass: { label: "Baixo", color: "#34d399" },
  other: { label: "Outros", color: "#60a5fa" },
  guitar: { label: "Guitarra", color: "#f87171" },
  piano: { label: "Piano", color: "#a78bfa" },
};

export function stemLabel(name: string | null | undefined): string {
  return (name && STEMS[name]?.label) || name || "Stem";
}

export function stemColor(name: string | null | undefined): string {
  return (name && STEMS[name]?.color) || "#9ca3af";
}

export function deviceLabel(device: string): string {
  if (device === "cuda") return "GPU (CUDA)";
  if (device === "cpu") return "CPU";
  if (device === "cache") return "cache";
  return device;
}

/**
 * Gain per layer for a listening mode. "original": only the song. "stems": the enabled stems,
 * each multiplied by 1/outputGain to undo the anti-clipping scale applied to the files.
 */
export function layerLevels(
  mode: "original" | "stems",
  stems: string[],
  enabled: Record<string, boolean>,
  outputGain: number,
): Record<string, number> {
  const stemLevel = outputGain > 0 ? 1 / outputGain : 1;
  const levels: Record<string, number> = { original: mode === "original" ? 1 : 0 };
  for (const stem of stems) levels[stem] = mode === "stems" && enabled[stem] !== false ? stemLevel : 0;
  return levels;
}
