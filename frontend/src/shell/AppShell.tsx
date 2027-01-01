import * as Dialog from "@radix-ui/react-dialog";
import { motion } from "motion/react";
import { Suspense, useEffect, useState, type ComponentType } from "react";
import { useMediaQuery } from "../hooks/useMediaQuery";
import { isMac, isPaletteShortcut, openPalette } from "../palette/openPalette";
import { PaletteHost } from "../palette/PaletteHost";
import { useWorkspaceStore, useWorkspaceStoreApi, type View } from "../state/workspaces";
import { lazyRetry } from "../ui/lazyRetry";
import { fadeSlide, useReducedMotionSafe } from "../ui/motion";
import { Shimmer } from "../ui/Shimmer";
import { PublicNotice } from "./PublicNotice";
import { isShortcutsKey, onOpenShortcuts } from "./shortcuts";
import { ShortcutsSheet } from "./ShortcutsSheet";
import { Sidebar } from "./Sidebar";
import { Toolbar } from "./Toolbar";
import { DEFAULT_VIEWS, PANEL_ID, tabId, VIEW_ORDER, type ViewComponents, type ViewProps } from "./views";
import { useRecoverMissingWorkspace } from "./workspaceQueries";

// Overlays load the first time they are needed, then stay mounted so their open/close animations and focus
// hand-back behave as before. (The palette's lazy loading lives in PaletteHost.)
const OVERLAY_FAILED = "fixed bottom-4 left-1/2 z-50 -translate-x-1/2 rounded-card bg-raised px-4 py-3 shadow-float";
const SettingsDialog = lazyRetry<{ open: boolean; onClose: () => void }>(() => import("../features/settings/SettingsDialog").then((m) => ({ default: m.SettingsDialog })), {
  message: "Couldn't load settings.",
  className: OVERLAY_FAILED,
});
const TableInspector = lazyRetry<{ wid: string }>(() => import("../inspector/TableInspector").then((m) => ({ default: m.TableInspector })), {
  message: "Couldn't load the table inspector.",
  className: OVERLAY_FAILED,
});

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

/** The frame: a mountain scene behind everything, a floating glass sidebar, and the canvas that hosts the active
 *  view. Every view is transparent, so the panes in it read as glass over the scene. */
export function AppShell({ views = DEFAULT_VIEWS }: { views?: ViewComponents }) {
  const store = useWorkspaceStoreApi();
  const wid = useWorkspaceStore((s) => s.activeId);
  const view = useWorkspaceStore((s) => (s.activeId ? s.workspaces[s.activeId]?.view : undefined) ?? "briefing");
  const narrow = useMediaQuery(NARROW_QUERY);
  const [sidebarOpen, setSidebarOpen] = useState(false);
  const [settingsOpen, setSettingsOpen] = useState(false);
  const [settingsLoaded, setSettingsLoaded] = useState(false);
  const [shortcutsOpen, setShortcutsOpen] = useState(false);
  const inspecting = useWorkspaceStore((s) => (s.activeId ? s.workspaces[s.activeId]?.inspector != null : false));
  const [inspectorLoaded, setInspectorLoaded] = useState(false);
  const { transition } = useReducedMotionSafe();
  const mac = isMac();
  useRecoverMissingWorkspace();

  const setView = (v: View) => {
    if (wid) store.dispatch(wid, { type: "view", view: v });
  };

  useEffect(() => onOpenShortcuts(() => setShortcutsOpen(true)), []);

  // Once the first view is up, fetch the other views and the inspector while the browser is idle. A view whose
  // code is already in shows at once: one that has to load shows a placeholder, and React then keeps the view
  // back until 300 ms after the placeholder appeared, however quickly the code arrived.
  useEffect(() => {
    const preload = () => {
      for (const v of VIEW_ORDER) (views[v] as { preload?: () => void }).preload?.();
      TableInspector.preload();
    };
    if (typeof requestIdleCallback !== "function") {
      const t = setTimeout(preload, 500);
      return () => clearTimeout(t);
    }
    const cancel = cancelIdleCallback;
    const id = requestIdleCallback(preload, { timeout: 2000 });
    return () => cancel(id);
  }, [views]);

  // ⌘1–⌘6 (Ctrl on other platforms) switch views. ⌘K opens the palette from anywhere, even a text field;
  // ? shows the shortcuts, except while typing.
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (isPaletteShortcut(e, mac)) {
        e.preventDefault();
        openPalette();
        return;
      }
      if (isShortcutsKey(e) && !isEditable(e.target) && !e.defaultPrevented) {
        e.preventDefault();
        setShortcutsOpen(true);
        return;
      }
      const mod = mac ? e.metaKey && !e.ctrlKey : e.ctrlKey && !e.metaKey;
      if (!mod || e.altKey || e.shiftKey || isEditable(e.target)) return;
      const i = VIEW_ORDER.findIndex((_, n) => e.key === String(n + 1));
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

  // First use mounts an overlay (adjusted during render, not in an effect); it stays mounted afterwards.
  if (settingsOpen && !settingsLoaded) setSettingsLoaded(true);
  if (inspecting && !inspectorLoaded) setInspectorLoaded(true);

  const Current = views[view];
  // A view whose code isn't in yet shows the placeholder here, outside Suspense, and swaps in once the code
  // arrives. Through Suspense, React would hold the view back until 300 ms after the placeholder appeared.
  const chunk = Current as Partial<{ isLoaded: () => boolean; load: () => Promise<void> }>;
  const [, setArrived] = useState(0);
  const [chunkFailed, setChunkFailed] = useState<{ view: ComponentType<ViewProps> } | null>(null);
  const waiting = chunk.isLoaded !== undefined && !chunk.isLoaded() && chunkFailed?.view !== Current;
  useEffect(() => {
    if (!waiting || !chunk.load) return;
    let live = true;
    chunk.load().then(
      () => live && setArrived((n) => n + 1),
      () => live && setChunkFailed({ view: Current }), // render it anyway: its boundary shows the error and a retry
    );
    return () => {
      live = false;
    };
  }, [waiting, Current, chunk]);
  const ask = view === "ask";
  // The Data map is its own scrolling canvas, edge to edge.
  const map = view === "data";

  return (
    <div className={`grid h-full ${narrow ? "grid-cols-1" : "grid-cols-[236px_1fr]"}`}>
      <div aria-hidden="true" className="scenery" />
      {!narrow && (
        <div className="min-h-0 py-3 pl-3">
          <Sidebar />
        </div>
      )}
      {narrow && (
        <Dialog.Root open={sidebarOpen} onOpenChange={setSidebarOpen}>
          <Dialog.Portal>
            <Dialog.Overlay className="fixed inset-0 z-40 bg-[var(--backdrop)]" style={{ animation: "ui-fade-in 200ms ease-out" }} />
            <Dialog.Content
              aria-describedby={undefined}
              className="fixed inset-y-0 left-0 z-50 w-[272px] max-w-[85vw] p-2 outline-none"
              style={{ animation: "ui-slide-in-left 220ms cubic-bezier(0.2, 0.9, 0.3, 1)" }}
            >
              <Dialog.Title className="sr-only">Sidebar</Dialog.Title>
              <Sidebar onNavigate={() => setSidebarOpen(false)} />
            </Dialog.Content>
          </Dialog.Portal>
        </Dialog.Root>
      )}

      <main className="flex min-h-0 min-w-0 flex-col">
        <Toolbar
          wid={wid}
          view={view}
          onView={setView}
          shortcutKey={mac ? "Meta" : "Control"}
          narrow={narrow}
          onShowSidebar={() => setSidebarOpen(true)}
          onOpenSettings={() => setSettingsOpen(true)}
        />
        <PublicNotice />
        <div className={`relative min-h-0 flex-1 ${map ? "overflow-hidden" : "overflow-y-auto"}`}>
          <div
            role="tabpanel"
            id={PANEL_ID}
            aria-labelledby={tabId(view)}
            // Ask fills the canvas height so its composer can float at the bottom; the map fills it edge to edge;
            // the others pad below.
            className={
              `on-scene ${map ? "h-full" : `mx-auto box-content max-w-[1040px] px-5 sm:px-10 ${ask ? "flex min-h-full flex-col" : "pb-16"}`}`
            }
          >
            <Suspense fallback={<ViewFallback />}>
              {wid && waiting && <ViewFallback />}
              {wid && !waiting && (
                <motion.div
                  key={`${wid}:${view}`}
                  variants={fadeSlide}
                  initial="hidden"
                  animate="visible"
                  transition={transition}
                  className={ask ? "flex flex-1 flex-col" : map ? "h-full" : undefined}
                >
                  <Current wid={wid} openSettings={() => setSettingsOpen(true)} />
                </motion.div>
              )}
            </Suspense>
          </div>
        </div>
      </main>

      {/* Overlays whichever view is showing. */}
      <Suspense fallback={null}>{wid && inspectorLoaded && <TableInspector wid={wid} />}</Suspense>
      <Suspense fallback={null}>
        {settingsLoaded && <SettingsDialog open={settingsOpen} onClose={() => setSettingsOpen(false)} />}
      </Suspense>
      {wid && <PaletteHost wid={wid} onOpenSettings={() => setSettingsOpen(true)} />}
      <ShortcutsSheet open={shortcutsOpen} onClose={() => setShortcutsOpen(false)} />
    </div>
  );
}
