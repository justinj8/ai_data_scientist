import { VIEW_LABEL, VIEW_ORDER } from "./views";

/** "Show keyboard shortcuts" requests (the ? key, the command palette) reach the shell through this event. */
export const SHORTCUTS_EVENT = "adsci:open-shortcuts";

export function openShortcuts(): void {
  window.dispatchEvent(new Event(SHORTCUTS_EVENT));
}

/** Handle "show shortcuts" requests. Returns the unsubscribe function. */
export function onOpenShortcuts(open: () => void): () => void {
  window.addEventListener(SHORTCUTS_EVENT, open);
  return () => window.removeEventListener(SHORTCUTS_EVENT, open);
}

/** `?` on its own (Shift is how most layouts type it); never with ⌘, Ctrl or Alt. */
export function isShortcutsKey(e: Pick<KeyboardEvent, "key" | "metaKey" | "ctrlKey" | "altKey">): boolean {
  return e.key === "?" && !e.metaKey && !e.ctrlKey && !e.altKey;
}

export type Shortcut = { keys: string[]; label: string };
export type ShortcutGroup = { title: string; items: Shortcut[] };

/** Every shortcut the app answers to, in the platform's own spelling (⌘ on a Mac, Ctrl elsewhere). */
export function shortcutGroups(mac: boolean): ShortcutGroup[] {
  const mod = mac ? "⌘" : "Ctrl";
  return [
    {
      title: "Anywhere",
      items: [
        { keys: [mod, "K"], label: "Search, run a command or ask a question" },
        { keys: ["?"], label: "Show these shortcuts" },
        { keys: ["Esc"], label: "Close a sheet, the palette or an open finding" },
      ],
    },
    {
      title: "Views",
      items: VIEW_ORDER.map((v, i) => ({ keys: [mod, String(i + 1)], label: VIEW_LABEL[v] })),
    },
    {
      title: "Ask",
      items: [
        { keys: ["↵"], label: "Send the question" },
        { keys: ["⇧", "↵"], label: "New line" },
        { keys: ["↑"], label: "Bring back your last question (in an empty composer)" },
        { keys: ["Esc"], label: "Stop the running question" },
      ],
    },
    {
      title: "Command palette",
      items: [
        { keys: ["↑", "↓"], label: "Move through the results" },
        { keys: ["↵"], label: "Run the command, or ask what you typed" },
      ],
    },
  ];
}
