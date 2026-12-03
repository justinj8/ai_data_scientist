import { useMutation, useQuery } from "@tanstack/react-query";
import { Combine, Ellipsis, Pencil, RefreshCw, SquarePen, Trash2 } from "lucide-react";
import { useState } from "react";
import { api } from "../api/client";
import type { DatasetOut, DatasetStatus } from "../api/types";
import { useWorkspaceStoreApi, type InspectTarget } from "../state/workspaces";
import { Button } from "../ui/Button";
import { ContextMenuArea, Menu, type MenuItem } from "../ui/Menu";
import { Sheet } from "../ui/Sheet";
import { Spinner } from "../ui/Spinner";
import { COMBINED_SOURCE } from "../views/combine/catalog";
import { deleteDescription, refreshFailure } from "../views/combine/describe";
import { recipeSummary, refLabel } from "../views/combine/recipe";
import { queryNameHint, useRenameDataset, useRenameFocus } from "../views/combine/rename";
import { RenameField } from "../views/combine/RenameField";
import { useInvalidateCombined } from "./combinedQueries";
import { SidebarItem } from "./SidebarItem";

const ICON = { size: 16, strokeWidth: 1.75 } as const;

const BADGE: Partial<Record<DatasetStatus, { label: string; className: string }>> = {
  partial: { label: "Partial", className: "bg-orange/12 text-orange" },
  broken: { label: "Broken", className: "bg-red/12 text-red" },
};

/**
 * The sidebar's Combined group under Data: each saved dataset with its rows and a Partial or Broken badge. Its
 * context menu and "…" menu offer Refresh, Edit, Rename and Delete (Delete confirms first).
 */
export function CombinedSection({
  wid,
  inspected,
  onInspect,
  onEdit,
}: {
  wid: string;
  inspected: InspectTarget | null;
  onInspect: (target: InspectTarget) => void;
  onEdit: (datasetId: string) => void;
}) {
  const store = useWorkspaceStoreApi();
  const datasets = useQuery({ queryKey: ["datasets", wid], queryFn: () => api.listDatasets(wid) });
  const invalidate = useInvalidateCombined(wid);
  const list = datasets.data?.datasets ?? [];
  const isInspected = (ds: DatasetOut) => inspected?.source === COMBINED_SOURCE && inspected.table === ds.slug;

  const refresh = useMutation({ mutationFn: (id: string) => api.refreshDataset(wid, id), onSettled: invalidate });
  const rename = useRenameDataset(wid);
  const [deleting, setDeleting] = useState<DatasetOut | null>(null);
  const remove = useMutation({
    mutationFn: (ds: DatasetOut) => api.deleteDataset(wid, ds.id),
    onSuccess: (_r, ds) => {
      if (isInspected(ds)) store.dispatch(wid, { type: "inspect", target: null });
      setDeleting(null);
    },
    onSettled: invalidate,
  });

  const [renaming, setRenaming] = useState<string | null>(null);
  // Rename swaps the row for a field; it takes focus once the menu has closed (the menu would take it back).
  const { field: renameField, choose: chooseRename, onCloseAutoFocus: focusRename } = useRenameFocus();

  const error = refresh.error
    ? `Couldn't refresh: ${refresh.error.message}`
    : ((refresh.data && refreshFailure(refresh.data.datasets)) ?? rename.error?.message ?? datasets.error?.message);
  if (list.length === 0 && !error) return null;
  const label = refLabel(list);

  const itemsFor = (ds: DatasetOut): MenuItem[] => [
    { label: "Refresh", icon: <RefreshCw {...ICON} />, onSelect: () => refresh.mutate(ds.id), disabled: ds.status === "broken" },
    { label: "Edit", icon: <SquarePen {...ICON} />, onSelect: () => onEdit(ds.id) },
    {
      label: "Rename",
      icon: <Pencil {...ICON} />,
      onSelect: () => {
        chooseRename();
        rename.reset();
        setRenaming(ds.id);
      },
    },
    {
      label: "Delete",
      icon: <Trash2 {...ICON} />,
      destructive: true,
      onSelect: () => {
        remove.reset();
        setDeleting(ds);
      },
    },
  ];

  return (
    <div>
      <div className="flex h-[22px] items-center gap-1.5 pl-2.5 text-[12px] leading-4 font-medium text-secondary">
        <Combine aria-hidden="true" size={12} strokeWidth={2} className="shrink-0 text-purple" />
        Combined
      </div>
      {list.map((ds) => {
        const badge = BADGE[ds.status];
        // A failed refresh kept the old snapshot: a quiet note on the row, the reason on hover (not an alert).
        const stale = badge ? null : refreshFailure([ds]);
        const items = itemsFor(ds);
        return (
          <ContextMenuArea key={ds.id} items={items} onCloseAutoFocus={focusRename}>
            {/* The "…" button floats over the count (shown on hover or focus), so counts line up with the tables above. */}
            <div className="group relative flex min-w-0 items-center">
              {renaming === ds.id ? (
                <RenameField
                  ref={renameField}
                  name={ds.name}
                  className="my-px mr-6 py-0.5"
                  hint={queryNameHint}
                  onDone={(name) => {
                    setRenaming(null);
                    if (name && name !== ds.name) rename.mutate({ ds, name });
                  }}
                />
              ) : (
                <SidebarItem
                  title={recipeSummary(ds, label)}
                  active={isInspected(ds)}
                  onClick={() => onInspect({ source: COMBINED_SOURCE, table: ds.slug })}
                  className="flex-1 [@media(hover:none)]:pr-8"
                  trailing={
                    <span className="flex items-center gap-1.5 transition-opacity duration-100 group-hover:opacity-0 group-has-[[data-row-menu]:focus-visible]:opacity-0 group-has-[[data-row-menu][data-state=open]]:opacity-0 [@media(hover:none)]:opacity-100">
                      {badge && (
                        <span title={ds.problem ?? undefined} className={`rounded-[5px] px-1.5 text-[11px] leading-[17px] font-semibold ${badge.className}`}>
                          {badge.label}
                        </span>
                      )}
                      {stale && (
                        <span title={stale} className="rounded-[5px] bg-black/6 px-1.5 text-[11px] leading-[17px] font-medium text-secondary dark:bg-white/10">
                          Stale<span className="sr-only">: {stale}</span>
                        </span>
                      )}
                      {refresh.isPending && refresh.variables === ds.id ? (
                        <Spinner size={12} label={`Refreshing ${ds.name}`} />
                      ) : (
                        ds.rows != null && ds.rows.toLocaleString()
                      )}
                    </span>
                  }
                >
                  {ds.name}
                </SidebarItem>
              )}
              <Menu items={items} onCloseAutoFocus={focusRename}>
                <button
                  type="button"
                  data-row-menu
                  aria-label={`Options for ${ds.name}`}
                  className="absolute top-1/2 right-0.5 inline-flex size-[22px] shrink-0 -translate-y-1/2 items-center justify-center rounded-[6px] text-tertiary opacity-0 transition-opacity duration-100 group-hover:opacity-100 hover:bg-black/6 hover:text-label focus-visible:opacity-100 data-[state=open]:opacity-100 dark:hover:bg-white/10 [@media(hover:none)]:opacity-100"
                >
                  <Ellipsis {...ICON} />
                </button>
              </Menu>
            </div>
          </ContextMenuArea>
        );
      })}
      {error && (
        <p role="alert" className="px-2.5 pt-1 text-[12px] leading-4 text-red">
          {error}
        </p>
      )}

      <Sheet
        open={deleting !== null}
        onOpenChange={(o) => !o && !remove.isPending && setDeleting(null)}
        title={deleting ? `Delete ${deleting.name}?` : "Delete"}
        description={deleting ? deleteDescription(deleting, list) : undefined}
      >
        {remove.error && (
          <p role="alert" className="t-callout mb-3 text-red">
            {remove.error.message}
          </p>
        )}
        <div className="flex justify-end gap-2 pt-2">
          <Button onClick={() => setDeleting(null)} disabled={remove.isPending}>
            Cancel
          </Button>
          <Button variant="destructive" onClick={() => deleting && remove.mutate(deleting)} disabled={remove.isPending}>
            {remove.isPending ? "Deleting…" : "Delete"}
          </Button>
        </div>
      </Sheet>
    </div>
  );
}
