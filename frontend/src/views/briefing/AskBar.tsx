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
      className="glass mx-auto mt-6 flex w-[min(620px,92%)] items-center gap-3 rounded-[18px] px-[18px] py-[14px] text-left transition-colors duration-150 hover:bg-[var(--glass-hover)]"
    >
      <span className="min-w-0 flex-1 truncate text-[16px] leading-[22px] text-tertiary">Ask anything about your data</span>
      <kbd className="hairline shrink-0 rounded-[6px] px-1.5 py-0.5 font-sans text-[12px] leading-4 text-tertiary">
        {mac ? "⌘K" : "Ctrl K"}
      </kbd>
    </button>
  );
}
