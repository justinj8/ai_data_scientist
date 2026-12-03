/** Thin-line symbols for empty states, drawn on a 24-unit grid like SF Symbols: one weight, round caps, no fills. */
const PATHS = {
  // A rising trend on a pair of axes, its last stretch an arrow.
  chart: (
    <>
      <path d="M4 4v15.5h16" />
      <path d="M7.5 15.5 11 12l2.5 2 4.5-5" />
      <path d="M15.5 9H18v2.5" />
    </>
  ),
  // A speech bubble holding a small line chart.
  ask: (
    <>
      <path d="M5 5h14a1.5 1.5 0 0 1 1.5 1.5v8.5a1.5 1.5 0 0 1-1.5 1.5h-8l-4 3.5v-3.5H5A1.5 1.5 0 0 1 3.5 15V6.5A1.5 1.5 0 0 1 5 5Z" />
      <path d="M7.5 13 10 10.5l2 1.5 4.5-4" />
    </>
  ),
  // A board of four tiles of different heights.
  board: (
    <>
      <rect x="3.5" y="4" width="7" height="6.5" rx="1.5" />
      <rect x="13.5" y="4" width="7" height="9" rx="1.5" />
      <rect x="3.5" y="13.5" width="7" height="6.5" rx="1.5" />
      <rect x="13.5" y="16" width="7" height="4" rx="1.5" />
    </>
  ),
} as const;

export type GlyphName = keyof typeof PATHS;

/** An empty state's symbol: the line drawing in the accent color on a softly tinted rounded tile. Decorative. */
export function Glyph({ name, className = "" }: { name: GlyphName; className?: string }) {
  return (
    <span
      aria-hidden="true"
      className={`inline-flex size-[72px] items-center justify-center rounded-[20px] bg-[color-mix(in_srgb,var(--accent)_9%,transparent)] text-accent shadow-[inset_0_0_0_1px_color-mix(in_srgb,var(--accent)_16%,transparent)] ${className}`}
    >
      <svg viewBox="0 0 24 24" width="36" height="36" fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round">
        {PATHS[name]}
      </svg>
    </span>
  );
}
