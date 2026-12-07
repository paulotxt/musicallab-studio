import type { LucideIcon } from "lucide-react";

interface PhaseNoticeProps {
  icon: LucideIcon;
  title: string;
  phase: string;
  description: string;
  items: string[];
}

/** Explicit "not implemented yet" state: the spec forbids fake controls or simulated results. */
export function PhaseNotice({ icon: Icon, title, phase, description, items }: PhaseNoticeProps) {
  return (
    <div className="flex h-full items-center justify-center p-8">
      <div className="max-w-lg rounded-md border border-dashed border-border bg-surface p-6">
        <div className="flex items-center gap-3">
          <Icon size={20} className="text-accent" />
          <h1 className="text-xl font-semibold">{title}</h1>
          <span className="rounded-sm bg-surface-2 px-2 py-0.5 text-xs text-warning">Ainda não implementado · {phase}</span>
        </div>
        <p className="mt-3 text-sm text-text-muted">{description}</p>
        <ul className="mt-4 grid grid-cols-2 gap-x-4 gap-y-1 text-xs text-text-muted">
          {items.map((item) => (
            <li key={item}>· {item}</li>
          ))}
        </ul>
      </div>
    </div>
  );
}
