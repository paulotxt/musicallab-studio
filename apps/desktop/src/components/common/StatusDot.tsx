type Tone = "success" | "warning" | "danger" | "muted";

const TONES: Record<Tone, string> = {
  success: "bg-success",
  warning: "bg-warning",
  danger: "bg-danger",
  muted: "bg-text-muted",
};

export function StatusDot({ tone, label }: { tone: Tone; label: string }) {
  return (
    <span className="inline-flex items-center gap-2 text-xs text-text-muted">
      <span className={`h-2 w-2 rounded-full ${TONES[tone]}`} aria-hidden />
      {label}
    </span>
  );
}
