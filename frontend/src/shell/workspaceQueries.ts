import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api } from "../api/client";
import type { Workspace } from "../api/types";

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

/** The model a workspace asks with: its saved choice, else the server default. */
export function useWorkspaceModel(wid: string | null) {
  const list = useWorkspaces();
  const models = useQuery({ queryKey: ["models"], queryFn: api.models, staleTime: 60_000 });
  const patch = usePatchWorkspace();
  const saved = list.data?.find((w) => w.id === wid)?.model_key;
  const model = saved ?? models.data?.default ?? "opus";
  const setModel = (model_key: string) => {
    if (wid && model_key !== model) patch.mutate({ wid, patch: { model_key } });
  };
  /** False until the workspace list and model choices have loaded (or failed), so `model` is final. */
  const ready = list.isFetched && models.isFetched;
  return { model, setModel, ready };
}
