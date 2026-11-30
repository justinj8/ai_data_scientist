import type { HTMLAttributes } from "react";

export type PillTone = "neutral" | "accent" | "green" | "orange" | "red";

const TONE: Record<PillTone, string> = {
  neutral: "bg-fill text-secondary",
  accent: "bg-accent/15 text-accent",
  green: "bg-[var(--green-tint)] text-green",
  orange: "bg-orange/15 text-orange",
  red: "bg-red/15 text-red",
};

export function Pill({
  tone = "neutral",
  className = "",
  ...rest
}: HTMLAttributes<HTMLSpanElement> & { tone?: PillTone }) {
  return (
    <span
      className={`inline-flex items-center gap-1 rounded-full px-2.5 py-0.5 text-[12px] leading-4 font-medium tabular-nums ${TONE[tone]} ${className}`}
      {...rest}
    />
  );
}
