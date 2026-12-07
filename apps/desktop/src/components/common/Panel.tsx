import type { ReactNode } from "react";

interface PanelProps {
  title: string;
  actions?: ReactNode;
  children: ReactNode;
  className?: string;
}

export function Panel({ title, actions, children, className = "" }: PanelProps) {
  return (
    <section className={`flex min-h-0 flex-col rounded-md border border-border bg-surface ${className}`}>
      <header className="flex h-10 shrink-0 items-center justify-between border-b border-border px-4">
        <h2 className="text-xs font-semibold tracking-wider text-text-muted uppercase">{title}</h2>
        {actions && <div className="flex items-center gap-1">{actions}</div>}
      </header>
      <div className="min-h-0 flex-1 p-4">{children}</div>
    </section>
  );
}
