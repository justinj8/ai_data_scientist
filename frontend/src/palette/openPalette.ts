/**
 * The one seam between "open the command palette" requests and the palette itself (Task 18).
 *
 * Callers (the Briefing ask bar, the global ⌘K / Ctrl+K shortcut) call `openPalette()`, which dispatches a
 * cancelable `OPEN_PALETTE_EVENT` on `window`. The palette subscribes with `onOpenPalette(open)`, which claims
 * the event (`preventDefault`). `openPalette()` returns whether anything claimed it, so a caller can fall
 * back (the ask bar switches to the Ask view) while no palette is mounted.
 */
export const OPEN_PALETTE_EVENT = "adsci:open-palette";

export function openPalette(): boolean {
  const event = new Event(OPEN_PALETTE_EVENT, { cancelable: true });
  window.dispatchEvent(event);
  return event.defaultPrevented;
}

/** Handle palette-open requests. Returns the unsubscribe function. */
export function onOpenPalette(open: () => void): () => void {
  const handler = (e: Event) => {
    e.preventDefault();
    open();
  };
  window.addEventListener(OPEN_PALETTE_EVENT, handler);
  return () => window.removeEventListener(OPEN_PALETTE_EVENT, handler);
}

export function isMac(): boolean {
  const nav = typeof navigator === "undefined" ? undefined : navigator;
  return /Mac|iPhone|iPad|iPod/.test(nav?.platform || nav?.userAgent || "");
}

/** ⌘K on a Mac, Ctrl+K elsewhere (no Alt or Shift). */
export function isPaletteShortcut(e: KeyboardEvent, mac = isMac()): boolean {
  const mod = mac ? e.metaKey && !e.ctrlKey : e.ctrlKey && !e.metaKey;
  return mod && !e.altKey && !e.shiftKey && e.key.toLowerCase() === "k";
}
