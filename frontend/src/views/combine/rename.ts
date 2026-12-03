// Renaming a combined dataset, shared by the sidebar and the data map.
import { useMutation } from "@tanstack/react-query";
import { useRef } from "react";
import { api } from "../../api/client";
import type { DatasetOut } from "../../api/types";
import { useInvalidateCombined } from "../../shell/combinedQueries";
import { useWorkspaceStoreApi } from "../../state/workspaces";
import { COMBINED_SOURCE } from "./catalog";
import { nameKey } from "./recipe";

/**
 * Save a dataset under a new name, recipe unchanged. Its view is named after it, so an inspector open on the
 * dataset follows it to the new slug.
 */
export function useRenameDataset(wid: string) {
  const store = useWorkspaceStoreApi();
  const invalidate = useInvalidateCombined(wid);
  return useMutation({
    mutationFn: ({ ds, name }: { ds: DatasetOut; name: string }) => api.updateDataset(wid, ds.id, { ...ds.recipe, name }),
    onSuccess: (out, { ds }) => {
      const open = store.getWorkspace(wid).inspector;
      if (open?.source === COMBINED_SOURCE && open.table === ds.slug) {
        store.dispatch(wid, { type: "inspect", target: { source: COMBINED_SOURCE, table: out.slug } });
      }
    },
    onSettled: invalidate,
  });
}

/** Under the rename field: a new name is a new view name, and queries (SQL, notebooks) use it. */
export const queryNameHint = (name: string): string => `Queries use the new name: ${COMBINED_SOURCE}."${nameKey(name.trim()) || "…"}"`;

/**
 * Rename is chosen from a menu, which takes focus back to its trigger as it closes: `choose()` marks the choice,
 * and the menu's `onCloseAutoFocus` then hands focus to the field instead (pass it to every menu offering Rename).
 */
export function useRenameFocus() {
  const field = useRef<HTMLInputElement>(null);
  const chosen = useRef(false);
  return {
    field,
    choose: () => {
      chosen.current = true;
    },
    onCloseAutoFocus: (e: Event) => {
      if (!chosen.current) return;
      chosen.current = false;
      e.preventDefault();
      field.current?.focus();
      field.current?.select();
    },
  };
}
