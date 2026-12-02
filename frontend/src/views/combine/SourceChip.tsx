import type { ChipTone } from "./catalog";

// Calm tints: files green, databases blue, combined datasets purple.
const TONE: Record<ChipTone, string> = {
  file: "bg-[var(--green-tint)] text-green",
  database: "bg-accent/12 text-accent",
  combined: "bg-purple/14 text-purple",
};

/** Where a table comes from: "Excel", "CSV", "Postgres", "Combined"… */
export function SourceChip({ label, tone }: { label: string; tone: ChipTone }) {
  return (
    <span className={`inline-flex h-[18px] items-center rounded-[5px] px-1.5 text-[11px] leading-[13px] font-semibold ${TONE[tone]}`}>
      {label}
    </span>
  );
}
