/** Inline radius: the global :focus-visible rule would otherwise square a pill off on focus. */
export const PILL_RADIUS = { borderRadius: 9999 } as const;

/** A small surface pill with a hairline ring: follow-ups, starter questions and "Pin to Board". */
export const PILL =
  "inline-flex items-center gap-1.5 bg-surface px-3 py-1.5 text-left text-[13px] leading-[18px] text-label shadow-[0_0_0_.5px_rgba(0,0,0,.12)] transition-colors duration-150 hover:bg-fill disabled:pointer-events-none disabled:opacity-40 dark:shadow-[0_0_0_.5px_rgba(255,255,255,.18)]";
