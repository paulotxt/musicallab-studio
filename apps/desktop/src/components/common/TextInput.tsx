import type { InputHTMLAttributes, ReactNode } from "react";

interface TextInputProps extends InputHTMLAttributes<HTMLInputElement> {
  icon?: ReactNode;
}

export function TextInput({ icon, className = "", ...rest }: TextInputProps) {
  return (
    <label
      className={`flex h-8 items-center gap-2 rounded-sm border border-border bg-surface-2 px-2
        focus-within:border-accent ${className}`}
    >
      {icon && <span className="text-text-muted">{icon}</span>}
      <input
        className="h-full min-w-0 flex-1 bg-transparent text-sm text-text outline-none placeholder:text-text-muted"
        {...rest}
      />
    </label>
  );
}
