import type { HTMLAttributes } from "react";

/** Loading placeholder block. Size it with className (e.g. "h-4 w-40"). */
export function Shimmer({ className = "", style, ...rest }: HTMLAttributes<HTMLDivElement>) {
  return (
    <div
      aria-hidden="true"
      className={`rounded-control bg-fill ${className}`}
      style={{
        backgroundImage: "linear-gradient(90deg, transparent 0%, var(--separator) 50%, transparent 100%)",
        backgroundSize: "200% 100%",
        animation: "ui-shimmer 1.6s linear infinite",
        ...style,
      }}
      {...rest}
    />
  );
}
