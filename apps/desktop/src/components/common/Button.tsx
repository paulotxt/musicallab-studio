import type { ComponentProps, ReactNode } from "react";

type Variant = "primary" | "secondary" | "ghost" | "danger";

const VARIANTS: Record<Variant, string> = {
  primary: "bg-accent text-white hover:bg-accent-hover",
  secondary: "bg-surface-2 text-text hover:bg-surface-3 border border-border",
  ghost: "text-text-muted hover:text-text hover:bg-surface-2",
  danger: "bg-danger/90 text-white hover:bg-danger",
};

interface ButtonProps extends ComponentProps<"button"> {
  variant?: Variant;
  icon?: ReactNode;
  compact?: boolean;
}

export function Button({ variant = "secondary", icon, compact = false, className = "", children, ...rest }: ButtonProps) {
  return (
    <button
      type="button"
      className={`inline-flex items-center gap-1.5 rounded-sm font-medium transition-colors duration-100
        disabled:cursor-not-allowed disabled:opacity-40 ${compact ? "h-7 px-2 text-xs" : "h-8 px-3 text-sm"}
        ${VARIANTS[variant]} ${className}`}
      {...rest}
    >
      {icon}
      {children}
    </button>
  );
}
