import { Suspense, useEffect, useRef, useState } from "react";
import { lazyRetry } from "../ui/lazyRetry";
import { onOpenPalette } from "./openPalette";

let failed = false; // the chunk rejected; the next open request tries again

type PaletteProps = { wid: string; onOpenSettings: () => void; openOnMount?: boolean };
const CommandPalette = lazyRetry<PaletteProps>(() => import("./CommandPalette").then((m) => ({ default: m.CommandPalette })), {
  message: "Couldn't load the command palette.",
  className: "fixed bottom-4 left-1/2 z-50 -translate-x-1/2 rounded-card bg-raised px-4 py-3 shadow-float",
  onError: () => {
    failed = true;
  },
  onRetry: () => {
    failed = false;
  },
});

/**
 * The always-mounted stand-in for the command palette. The palette itself (cmdk, fuzzy search, the workspace
 * queries) loads on the first open request: this listener claims the `openPalette()` seam so callers know
 * something will answer, loads the palette, and tells it to open as soon as it mounts. After that the palette
 * claims the seam itself.
 */
export function PaletteHost({ wid, onOpenSettings }: { wid: string; onOpenSettings: () => void }) {
  const [loaded, setLoaded] = useState(false);
  const requested = useRef(false);
  const [attempt, setAttempt] = useState(0);

  useEffect(
    () =>
      onOpenPalette(() => {
        if (failed) {
          // The chunk failed earlier: start over with a fresh import and open when it arrives.
          failed = false;
          CommandPalette.reset();
          setAttempt((n) => n + 1);
          return;
        }
        if (requested.current) return; // the palette is mounted, or on its way and will open itself
        requested.current = true;
        setLoaded(true);
      }),
    [],
  );

  if (!loaded) return null;
  return (
    <Suspense fallback={null}>
      <CommandPalette key={attempt} wid={wid} onOpenSettings={onOpenSettings} openOnMount />
    </Suspense>
  );
}
