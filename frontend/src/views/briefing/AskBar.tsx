import { isMac } from "../../palette/openPalette";

/**
 * The floating Spotlight-style bar under the headline. It is a button, not a field: it opens the command
 * palette, where typing turns into "Ask: …". `onOpen` decides what that means (see BriefingView).
 */
export function AskBar({ onOpen }: { onOpen: () => void }) {
  const mac = isMac();
  return (
    <button
      type="button"
      onClick={onOpen}
      aria-keyshortcuts={mac ? "Meta+K" : "Control+K"}
      // Inline radius: the global :focus-visible rule would otherwise square the corners off on focus.
      style={{ borderRadius: 16 }}
      className="mx-auto mt-6 flex w-[min(620px,92%)] items-center gap-3 bg-[color-mix(in_srgb,var(--surface)_92%,transparent)] px-[18px] py-[14px] text-left shadow-[0_0_0_.5px_rgba(0,0,0,.1),0_12px_40px_-8px_rgba(0,0,0,.18)] backdrop-blur-[20px] transition-shadow duration-150 hover:shadow-[0_0_0_.5px_rgba(0,0,0,.14),0_14px_44px_-8px_rgba(0,0,0,.24)] dark:shadow-[0_0_0_.5px_rgba(255,255,255,.12),0_12px_40px_-8px_rgba(0,0,0,.7)] dark:hover:shadow-[0_0_0_.5px_rgba(255,255,255,.2),0_14px_44px_-8px_rgba(0,0,0,.8)]"
    >
      <span className="min-w-0 flex-1 truncate text-[16px] leading-[22px] text-tertiary">Ask anything about your data</span>
      <kbd className="hairline shrink-0 rounded-[6px] px-1.5 py-0.5 font-sans text-[12px] leading-4 text-tertiary">
        {mac ? "⌘K" : "Ctrl K"}
      </kbd>
    </button>
  );
}
