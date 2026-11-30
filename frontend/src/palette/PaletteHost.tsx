import { lazy, Suspense, useEffect, useRef, useState } from "react";
import { onOpenPalette } from "./openPalette";

const CommandPalette = lazy(() => import("./CommandPalette").then((m) => ({ default: m.CommandPalette })));

/**
 * The always-mounted stand-in for the command palette. The palette itself (cmdk, fuzzy search, the workspace
 * queries) loads on the first open request: this listener claims the `openPalette()` seam so callers know
 * something will answer, loads the palette, and tells it to open as soon as it mounts. After that the palette
 * claims the seam itself.
 */
export function PaletteHost({ wid, onOpenSettings }: { wid: string; onOpenSettings: () => void }) {
  const [loaded, setLoaded] = useState(false);
  const requested = useRef(false);

  useEffect(
    () =>
      onOpenPalette(() => {
        if (requested.current) return; // the palette is mounted, or on its way and will open itself
        requested.current = true;
        setLoaded(true);
      }),
    [],
  );

  if (!loaded) return null;
  return (
    <Suspense fallback={null}>
      <CommandPalette wid={wid} onOpenSettings={onOpenSettings} openOnMount />
    </Suspense>
  );
}
