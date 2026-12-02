import { useMutation, useQuery } from "@tanstack/react-query";
import { Ellipsis, Pencil, RefreshCw, SquarePen, Trash2 } from "lucide-react";
import { useRef, useState, type RefObject } from "react";
import { api } from "../api/client";
import type { DatasetOut, DatasetStatus } from "../api/types";
import type { InspectTarget } from "../state/workspaces";
import { Button } from "../ui/Button";
import { ContextMenuArea, Menu, type MenuItem } from "../ui/Menu";
import { Sheet } from "../ui/Sheet";
import { Spinner } from "../ui/Spinner";
import { COMBINED_SOURCE } from "../views/combine/catalog";
import { refreshFailure } from "../views/combine/describe";
import { recipeSummary, refLabel } from "../views/combine/recipe";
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
  onInspectedChange,
}: {
  wid: string;
  inspected: InspectTarget | null;
  onInspect: (target: InspectTarget) => void;
  onEdit: (datasetId: string) => void;
  /** The inspected dataset was deleted (close the inspector) or renamed (follow it to its new view). */
  onInspectedChange: (next: InspectTarget | null) => void;
}) {
  const datasets = useQuery({ queryKey: ["datasets", wid], queryFn: () => api.listDatasets(wid) });
  const invalidate = useInvalidateCombined(wid);
  const list = datasets.data?.datasets ?? [];
  const isInspected = (ds: DatasetOut) => inspected?.source === COMBINED_SOURCE && inspected.table === ds.slug;

  const refresh = useMutation({ mutationFn: (id: string) => api.refreshDataset(wid, id), onSettled: invalidate });
  const rename = useMutation({
    mutationFn: ({ ds, name }: { ds: DatasetOut; name: string }) => api.updateDataset(wid, ds.id, { ...ds.recipe, name }),
    // The view is named after the dataset, so an open inspector follows it to the new name.
    onSuccess: (out, { ds }) => {
      if (isInspected(ds)) onInspectedChange({ source: COMBINED_SOURCE, table: out.slug });
    },
    onSettled: invalidate,
  });
  const [deleting, setDeleting] = useState<DatasetOut | null>(null);
  const remove = useMutation({
    mutationFn: (ds: DatasetOut) => api.deleteDataset(wid, ds.id),
    onSuccess: (_r, ds) => {
      if (isInspected(ds)) onInspectedChange(null);
      setDeleting(null);
    },
    onSettled: invalidate,
  });

  const [renaming, setRenaming] = useState<string | null>(null);
  // Rename swaps the row for a field; it takes focus once the menu has closed (the menu would take it back).
  const renameField = useRef<HTMLInputElement>(null);
  const renameChosen = useRef(false);
  const focusRename = (e: Event) => {
    if (!renameChosen.current) return;
    renameChosen.current = false;
    e.preventDefault();
    renameField.current?.focus();
    renameField.current?.select();
  };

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
        renameChosen.current = true;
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
      <div className="flex h-[22px] items-center pl-2.5 text-[12px] leading-4 text-secondary">Combined</div>
      {list.map((ds) => {
        const badge = BADGE[ds.status];
        const items = itemsFor(ds);
        return (
          <ContextMenuArea key={ds.id} items={items} onCloseAutoFocus={focusRename}>
            <div className="group flex min-w-0 items-center">
              {renaming === ds.id ? (
                <RenameField
                  ref={renameField}
                  name={ds.name}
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
                  className="flex-1"
                  trailing={
                    <span className="flex items-center gap-1.5">
                      {badge && (
                        <span title={ds.problem ?? undefined} className={`rounded-[5px] px-1.5 text-[11px] leading-[17px] font-semibold ${badge.className}`}>
                          {badge.label}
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
                  aria-label={`Options for ${ds.name}`}
                  className="inline-flex size-[22px] shrink-0 items-center justify-center rounded-[6px] text-tertiary opacity-0 transition-opacity duration-100 group-hover:opacity-100 hover:bg-black/6 hover:text-label focus-visible:opacity-100 data-[state=open]:opacity-100 dark:hover:bg-white/10 [@media(hover:none)]:opacity-100"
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
        description="Its recipe and snapshots are removed. The tables it reads stay as they are."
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

function RenameField({ ref, name, onDone }: { ref: RefObject<HTMLInputElement | null>; name: string; onDone: (name: string | null) => void }) {
  const [value, setValue] = useState(name);
  const done = useRef(false);
  const finish = (v: string | null) => {
    if (done.current) return; // Enter or Escape, then the blur as the field goes
    done.current = true;
    onDone(v);
  };
  return (
    <input
      ref={ref}
      aria-label="Dataset name"
      value={value}
      maxLength={80}
      onChange={(e) => setValue(e.target.value)}
      onKeyDown={(e) => {
        if (e.key === "Enter") finish(value.trim() || null);
        if (e.key === "Escape") {
          e.preventDefault();
          finish(null);
        }
      }}
      onBlur={() => finish(value.trim() || null)}
      className="my-px min-w-0 flex-1 rounded-[6px] bg-surface px-1.5 py-0.5 text-label shadow-[0_0_0_3px_color-mix(in_srgb,var(--accent)_30%,transparent)] outline-none"
    />
  );
}
