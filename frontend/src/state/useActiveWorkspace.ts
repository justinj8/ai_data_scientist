import { useEffect, useState } from "react";
import { api } from "../api/client";
import { readLastWorkspace, useWorkspaceStore, useWorkspaceStoreApi, writeLastWorkspace } from "./workspaces";

/** Resolves the workspace to show on load: the last one used if it still exists, else the first, else a new one. */
export function useActiveWorkspace(): { workspaceId: string | null; error: string | null } {
  const store = useWorkspaceStoreApi();
  const workspaceId = useWorkspaceStore((s) => s.activeId);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    (async () => {
      try {
        const { workspaces } = await api.listWorkspaces();
        const last = readLastWorkspace();
        const chosen = workspaces.find((x) => x.id === last) ?? workspaces[0] ?? (await api.createWorkspace());
        if (cancelled) return;
        writeLastWorkspace(chosen.id);
        store.setActive(chosen.id);
        setError(null);
      } catch (e) {
        if (!cancelled) setError(e instanceof Error ? e.message : "Could not reach the backend.");
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [store]);

  return { workspaceId, error };
}
