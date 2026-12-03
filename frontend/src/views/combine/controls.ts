// Compact controls for the combine sheet and the map popover: smaller than sheet fields, same hairline and focus ring.
const FOCUS = "outline-none focus-visible:shadow-[0_0_0_3px_color-mix(in_srgb,var(--accent)_30%,transparent)]";

// The hairline is a utility here (not the unlayered .hairline class) so the focus ring can replace it.
export const hairline = "shadow-[0_0_0_0.5px_var(--separator)]";

export const miniField = `h-7 min-w-0 rounded-[7px] bg-surface px-2 text-[13px] leading-4 text-label ${hairline} placeholder:text-tertiary ${FOCUS}`;

/** A quiet text button ("Change", "Add pair"). */
export const linkButton = `rounded-[5px] text-[13px] leading-4 font-medium text-accent hover:underline disabled:pointer-events-none disabled:opacity-40 ${FOCUS}`;

export const focusRing = FOCUS;

/** Marks an inline editor whose Escape closes itself, not the sheet or popover around it. */
export const ESCAPE_LOCAL = "[data-escape-local]";

/** For a sheet's or popover's `onEscapeKeyDown`: stay open when Escape came from an inline editor. */
export function keepEscapeLocal(event: KeyboardEvent) {
  if (event.target instanceof Element && event.target.closest(ESCAPE_LOCAL)) event.preventDefault();
}
