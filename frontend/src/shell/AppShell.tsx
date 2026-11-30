import * as Dialog from "@radix-ui/react-dialog";
import { motion } from "motion/react";
import { Suspense, useEffect, useState } from "react";
import { SettingsDialog } from "../features/settings/SettingsDialog";
import { useMediaQuery } from "../hooks/useMediaQuery";
import { TableInspector } from "../inspector/TableInspector";
import { isMac, isPaletteShortcut, openPalette } from "../palette/openPalette";
import { useWorkspaceStore, useWorkspaceStoreApi, type View } from "../state/workspaces";
import { fadeSlide, useReducedMotionSafe } from "../ui/motion";
import { Shimmer } from "../ui/Shimmer";
import { Sidebar } from "./Sidebar";
import { Toolbar } from "./Toolbar";
import { DEFAULT_VIEWS, PANEL_ID, tabId, VIEW_ORDER, type ViewComponents } from "./views";

export type { ViewComponents, ViewProps } from "./views";

export const NARROW_QUERY = "(max-width: 899px)";

/** Inputs, text areas, selects and editable regions keep ⌘/Ctrl+number for themselves. */
function isEditable(target: EventTarget | null): boolean {
  if (!(target instanceof HTMLElement)) return false;
  return target.isContentEditable || target.closest("input, textarea, select, [contenteditable]:not([contenteditable='false'])") !== null;
}

function ViewFallback() {
  return (
    <div className="space-y-6 pt-10" aria-hidden="true">
      <Shimmer className="h-9 w-2/3 max-w-[480px]" />
      <Shimmer className="h-4 w-1/2 max-w-[360px]" />
      <div className="grid gap-4 sm:grid-cols-3">
        <Shimmer className="h-36 rounded-card" />
        <Shimmer className="h-36 rounded-card" />
        <Shimmer className="h-36 rounded-card" />
      </div>
    </div>
  );
}

/** The Mac-app frame: a 212 px sidebar beside a glowing canvas that hosts the active view. */
export function AppShell({ views = DEFAULT_VIEWS }: { views?: ViewComponents }) {
  const store = useWorkspaceStoreApi();
  const wid = useWorkspaceStore((s) => s.activeId);
  const view = useWorkspaceStore((s) => (s.activeId ? s.workspaces[s.activeId]?.view : undefined) ?? "briefing");
  const narrow = useMediaQuery(NARROW_QUERY);
  const [sidebarOpen, setSidebarOpen] = useState(false);
  const [settingsOpen, setSettingsOpen] = useState(false);
  const { transition } = useReducedMotionSafe();
  const mac = isMac();

  const setView = (v: View) => {
    if (wid) store.dispatch(wid, { type: "view", view: v });
  };

  // ⌘1/⌘2/⌘3 (Ctrl on other platforms) switch views. ⌘K opens the palette from anywhere, even a text field;
  // until the palette exists (Task 18) it falls back to the Ask view.
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (isPaletteShortcut(e, mac)) {
        e.preventDefault();
        const active = store.getState().activeId;
        if (!openPalette() && active) store.dispatch(active, { type: "view", view: "ask" });
        return;
      }
      const mod = mac ? e.metaKey && !e.ctrlKey : e.ctrlKey && !e.metaKey;
      if (!mod || e.altKey || e.shiftKey || isEditable(e.target)) return;
      const i = ["1", "2", "3"].indexOf(e.key);
      const id = store.getState().activeId;
      if (i < 0 || !id) return;
      e.preventDefault();
      store.dispatch(id, { type: "view", view: VIEW_ORDER[i] });
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [store, mac]);

  // Crossing the 900 px line closes the overlay (adjusted during render, not in an effect).
  const [wasNarrow, setWasNarrow] = useState(narrow);
  if (wasNarrow !== narrow) {
    setWasNarrow(narrow);
    setSidebarOpen(false);
  }

  const Current = views[view];
  const ask = view === "ask";

  return (
    <div className={`grid h-full bg-bg ${narrow ? "grid-cols-1" : "grid-cols-[212px_1fr]"}`}>
      {!narrow && <Sidebar />}
      {narrow && (
        <Dialog.Root open={sidebarOpen} onOpenChange={setSidebarOpen}>
          <Dialog.Portal>
            <Dialog.Overlay className="fixed inset-0 z-40 bg-[var(--backdrop)]" style={{ animation: "ui-fade-in 200ms ease-out" }} />
            <Dialog.Content
              aria-describedby={undefined}
              className="shadow-float fixed inset-y-0 left-0 z-50 w-[260px] max-w-[85vw] bg-bg outline-none"
              style={{ animation: "ui-slide-in-left 220ms cubic-bezier(0.2, 0.9, 0.3, 1)" }}
            >
              <Dialog.Title className="sr-only">Sidebar</Dialog.Title>
              <Sidebar onNavigate={() => setSidebarOpen(false)} />
            </Dialog.Content>
          </Dialog.Portal>
        </Dialog.Root>
      )}

      {/* The Ask canvas is plain surface; the others glow. */}
      <main className="flex min-h-0 min-w-0 flex-col" style={{ background: ask ? "var(--surface)" : "var(--glow)" }}>
        <Toolbar
          wid={wid}
          view={view}
          onView={setView}
          shortcutKey={mac ? "Meta" : "Control"}
          narrow={narrow}
          onShowSidebar={() => setSidebarOpen(true)}
          onOpenSettings={() => setSettingsOpen(true)}
        />
        <div className="min-h-0 flex-1 overflow-y-auto">
          <div
            role="tabpanel"
            id={PANEL_ID}
            aria-labelledby={tabId(view)}
            // Ask fills the canvas height so its composer can float at the bottom; the others pad below.
            className={`mx-auto box-content max-w-[1040px] px-5 sm:px-10 ${ask ? "flex min-h-full flex-col" : "pb-16"}`}
          >
            <Suspense fallback={<ViewFallback />}>
              {wid && (
                <motion.div
                  key={`${wid}:${view}`}
                  variants={fadeSlide}
                  initial="hidden"
                  animate="visible"
                  transition={transition}
                  className={ask ? "flex flex-1 flex-col" : undefined}
                >
                  <Current wid={wid} openSettings={() => setSettingsOpen(true)} />
                </motion.div>
              )}
            </Suspense>
          </div>
        </div>
      </main>

      {/* Overlays whichever view is showing. */}
      {wid && <TableInspector wid={wid} />}
      <SettingsDialog open={settingsOpen} onClose={() => setSettingsOpen(false)} />
    </div>
  );
}
