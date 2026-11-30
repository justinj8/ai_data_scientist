import { useCallback, useEffect, useState } from "react";
import { api } from "../api/client";
import { readLastWorkspace, useWorkspaceStore, useWorkspaceStoreApi, writeLastWorkspace } from "./workspaces";

/**
 * Resolves the workspace to show: the last one used if it still exists, else the first, else a new one.
 * Runs on load and again whenever no workspace is active (e.g. after a delete whose follow-up failed).
 * `retry` re-runs it after an error.
 */
export function useActiveWorkspace(): { workspaceId: string | null; error: string | null; retry: () => void } {
  const store = useWorkspaceStoreApi();
  const workspaceId = useWorkspaceStore((s) => s.activeId);
  const missing = workspaceId === null;
  const [error, setError] = useState<string | null>(null);
  const [attempt, setAttempt] = useState(0);

  useEffect(() => {
    if (!missing) return;
    let cancelled = false;
    (async () => {
      try {
        const { workspaces } = await api.listWorkspaces();
        const last = readLastWorkspace();
        const chosen = workspaces.find((x) => x.id === last) ?? workspaces[0] ?? (await api.createWorkspace());
        if (cancelled) return;
        writeLastWorkspace(chosen.id);
        setError(null);
        store.setActive(chosen.id);
      } catch (e) {
        if (!cancelled) setError(e instanceof Error ? e.message : "Could not reach the backend.");
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [store, missing, attempt]);

  const retry = useCallback(() => {
    setError(null);
    setAttempt((n) => n + 1);
  }, []);

  return { workspaceId, error, retry };
}
