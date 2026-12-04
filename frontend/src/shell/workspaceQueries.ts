import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useRef } from "react";
import { api } from "../api/client";
import { useIsPublic, useModelKey } from "../api/publicMode";
import type { Workspace } from "../api/types";
import { useWorkspaceStoreApi } from "../state/workspaces";

export const WORKSPACES_KEY = ["workspaces"] as const;
type List = { workspaces: Workspace[] };

export function useWorkspaces() {
  return useQuery({ queryKey: WORKSPACES_KEY, queryFn: api.listWorkspaces, select: (d: List) => d.workspaces });
}

/** Rename or change the model of a workspace, updating the cached list right away. */
export function usePatchWorkspace() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (p: { wid: string; patch: { name?: string; model_key?: string } }) => api.updateWorkspace(p.wid, p.patch),
    onMutate: ({ wid, patch }) => {
      const before = qc.getQueryData<List>(WORKSPACES_KEY);
      if (before) {
        qc.setQueryData<List>(WORKSPACES_KEY, {
          workspaces: before.workspaces.map((w) => (w.id === wid ? { ...w, ...patch } : w)),
        });
      }
      return { before };
    },
    onError: (_e, _p, ctx) => {
      if (ctx?.before) qc.setQueryData(WORKSPACES_KEY, ctx.before);
    },
    onSettled: () => qc.invalidateQueries({ queryKey: WORKSPACES_KEY }),
  });
}

/**
 * The models the picker offers: the server's choices, or on the public demo the ones the visitor's own key
 * unlocked (none until they add a key).
 */
export function useModelChoices() {
  const isPublic = useIsPublic();
  const own = useModelKey();
  const models = useQuery({ queryKey: ["models"], queryFn: api.models, staleTime: 60_000, enabled: !isPublic });
  return { choices: isPublic ? (own?.models ?? []) : (models.data?.choices ?? []), serverDefault: models.data?.default, isFetched: isPublic || models.isFetched };
}

/** The model a workspace asks with: its saved choice, else the server default. */
export function useWorkspaceModel(wid: string | null) {
  const list = useWorkspaces();
  const isPublic = useIsPublic();
  const { choices, serverDefault, isFetched } = useModelChoices();
  const patch = usePatchWorkspace();
  const saved = list.data?.find((w) => w.id === wid)?.model_key;
  let model = saved ?? serverDefault ?? "opus";
  // A saved choice the visitor's key doesn't unlock (e.g. "opus" with an OpenAI key) falls back to their first model.
  if (isPublic && choices.length > 0 && !choices.some((c) => c.key === model || c.model.id === model)) model = choices[0].key;
  const setModel = (model_key: string) => {
    if (wid && model_key !== model) patch.mutate({ wid, patch: { model_key } });
  };
  /** False until the workspace list and model choices have loaded (or failed), so `model` is final. */
  const ready = list.isFetched && isFetched;
  return { model, setModel, ready };
}

/**
 * A swept workspace (or one that never was the visitor's) answers 404 "Workspace not found.". When that happens
 * to the one on screen, reload the list and move to its first workspace, making one if none are left.
 */
export function useRecoverMissingWorkspace() {
  const qc = useQueryClient();
  const store = useWorkspaceStoreApi();
  const busy = useRef(false);
  useEffect(() => {
    return qc.getQueryCache().subscribe((event) => {
      if (event.type !== "updated" || event.action.type !== "error" || busy.current) return;
      const err = event.action.error;
      const wid = store.getState().activeId;
      const missing = (err as { status?: number } | null)?.status === 404 && (err as Error).message === "Workspace not found.";
      if (!wid || !missing) return;
      if (!event.query.queryKey.includes(wid)) return;
      busy.current = true;
      void (async () => {
        try {
          const { workspaces } = await api.listWorkspaces();
          const next = workspaces.find((w) => w.id !== wid) ?? (await api.createWorkspace());
          store.remove(wid);
          store.setActive(next.id);
          await qc.invalidateQueries({ queryKey: WORKSPACES_KEY });
        } catch {
          /* the list is unreachable too; the next failed request tries again */
        } finally {
          busy.current = false;
        }
      })();
    });
  }, [qc, store]);
}
