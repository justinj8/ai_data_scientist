import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Combine, Database, Ellipsis, FileSpreadsheet, FlaskConical, Plus, RefreshCw, Trash2, Upload } from "lucide-react";
import { useState } from "react";
import { api, type ApiError } from "../api/client";
import type { SourceOut } from "../api/types";
import { ConnectionDialog } from "../features/data/ConnectionDialog";
import { useWorkspaceStore, useWorkspaceStoreApi } from "../state/workspaces";
import { Button } from "../ui/Button";
import { ContextMenuArea, Menu, type MenuItem } from "../ui/Menu";
import { Sheet } from "../ui/Sheet";
import { Spinner } from "../ui/Spinner";
import { quotedList } from "../views/combine/describe";
import { CombinedSection } from "./CombinedSection";
import { useInvalidateCombined } from "./combinedQueries";
import { SectionHeader, SidebarItem } from "./SidebarItem";
import { useDataActions } from "./useDataActions";

const ICON = { size: 16, strokeWidth: 1.75 } as const;
// Uploads live in this source's DuckDB, and so do every combined dataset's view and snapshots.
const FILES_SOURCE = "files";

export function DataSection({ wid, onNavigate }: { wid: string; onNavigate?: () => void }) {
  const store = useWorkspaceStoreApi();
  const inspected = useWorkspaceStore((s) => s.workspaces[wid]?.inspector ?? null);
  const data = useDataActions(wid);
  const [reconnecting, setReconnecting] = useState<SourceOut | null>(null);
  const [removing, setRemoving] = useState<SourceOut | null>(null);
  const [dragging, setDragging] = useState(false);

  const schema = useQuery({ queryKey: ["schema", wid], queryFn: () => api.getSchema(wid) });
  const { refresh, busy, warnings } = data;
  const sources = schema.data?.sources ?? [];
  const tableCount = sources.reduce((n, s) => n + (s.status === "ok" ? s.tables.length : 0), 0);

  const invalidateCombined = useInvalidateCombined(wid);
  // A source that combined datasets read answers 409 with their names; removing it anyway (force) leaves them
  // Broken. The uploads can't be forced away while any dataset exists: the server's detail says why.
  const remove = useMutation({
    mutationFn: ({ name, force }: { name: string; force: boolean }) =>
      force ? api.removeSource(wid, name, { force: true }) : api.removeSource(wid, name),
    onSuccess: (_r, { name }) => {
      if (inspected?.source === name) store.dispatch(wid, { type: "inspect", target: null });
      setRemoving(null);
      invalidateCombined();
    },
    onSettled: refresh,
  });
  const conflict = remove.error as ApiError | null;
  const inUse = conflict?.status === 409 && !!conflict.usedBy?.length;
  const blocked = inUse && removing?.name === FILES_SOURCE;
  const usedBy = inUse && !blocked ? conflict.usedBy! : null;
  const qc = useQueryClient();
  // Re-read the source on the server (database schemas are cached there), then refetch; the server also
  // schedules a briefing rebuild when the tables or row counts changed.
  const refreshSource = useMutation({
    mutationFn: (name: string) => api.refreshSource(wid, name),
    onSettled: () => {
      void refresh();
      void qc.invalidateQueries({ queryKey: ["briefing", wid] });
    },
  });
  const error = data.error ?? refreshSource.error ?? schema.error;

  const addItems = [
    { label: "Upload files", icon: <Upload {...ICON} />, onSelect: data.pickFiles },
    ...(data.canConnect ? [{ label: "Connect a database", icon: <Database {...ICON} />, onSelect: data.openConnect }] : []),
    { label: "Load sample data", icon: <FlaskConical {...ICON} />, onSelect: data.loadSample },
    // Needs two tables to combine (any sources); combined datasets count as tables too.
    { label: "Combine…", icon: <Combine {...ICON} />, onSelect: () => data.combine(), disabled: schema.isSuccess && tableCount < 2 },
  ];

  return (
    <section
      aria-labelledby="sidebar-data"
      onDragOver={(e) => {
        if (!e.dataTransfer.types.includes("Files")) return;
        e.preventDefault();
        setDragging(true);
      }}
      onDragLeave={(e) => {
        if (!e.currentTarget.contains(e.relatedTarget as Node | null)) setDragging(false);
      }}
      onDrop={(e) => {
        e.preventDefault();
        setDragging(false);
        const files = Array.from(e.dataTransfer.files);
        if (files.length) data.uploadFiles(files);
      }}
      className={`rounded-[9px] transition-shadow duration-150 ${dragging ? "shadow-[inset_0_0_0_1.5px_var(--accent)]" : ""}`}
    >
      <SectionHeader
        id="sidebar-data"
        action={
          <Menu items={addItems}>
            <button
              type="button"
              aria-label="Add data"
              className="inline-flex size-[22px] items-center justify-center rounded-[6px] text-tertiary transition-colors duration-100 hover:bg-black/6 hover:text-label dark:hover:bg-white/10"
            >
              <Plus {...ICON} />
            </button>
          </Menu>
        }
      >
        Data
      </SectionHeader>
      {data.host}

      <div className="mt-0.5 space-y-2">
        {sources.filter((src) => src.kind !== "combined").map((src) => (
          <SourceGroup
            key={src.name}
            source={src}
            inspected={inspected}
            onInspect={(table) => {
              store.dispatch(wid, { type: "inspect", target: { source: src.name, table } });
              onNavigate?.();
            }}
            onReconnect={() => setReconnecting(src)}
            onRefresh={() => (src.status === "unavailable" ? setReconnecting(src) : refreshSource.mutate(src.name))}
            onRemove={() => {
              remove.reset();
              setRemoving(src);
            }}
          />
        ))}
        <CombinedSection
          wid={wid}
          inspected={inspected}
          onInspect={(target) => {
            store.dispatch(wid, { type: "inspect", target });
            onNavigate?.();
          }}
          onEdit={(datasetId) => data.combine({ datasetId })}
        />
        {!schema.isLoading && sources.length === 0 && !busy && (
          <p className="px-2.5 py-1 text-[12px] leading-4 text-tertiary">{data.canConnect ? "Add files, a database or the sample data with +." : "Add files or the sample data with +."}</p>
        )}
        {busy && (
          <p className="flex items-center gap-2 px-2.5 py-1 text-[12px] text-tertiary">
            <Spinner size={12} label="Loading data" /> {data.uploading ? "Loading files…" : "Loading sample data…"}
          </p>
        )}
      </div>
      {error && (
        <p role="alert" className="px-2.5 pt-1 text-[12px] leading-4 text-red">
          {error.message}
        </p>
      )}
      {warnings.length > 0 && (
        <ul className="space-y-0.5 px-2.5 pt-1 text-[12px] leading-4 text-orange">
          {warnings.map((w) => (
            <li key={w}>{w}</li>
          ))}
        </ul>
      )}

      <ConnectionDialog
        open={reconnecting !== null}
        reconnect={reconnecting}
        sessionId={wid}
        onClose={() => setReconnecting(null)}
      />
      <Sheet
        open={removing !== null}
        onOpenChange={(o) => !o && !remove.isPending && setRemoving(null)}
        title={removing ? `Remove ${removing.name}?` : "Remove"}
        description="Its tables leave this workspace."
      >
        {usedBy ? (
          <div role="alert" className="t-callout mb-3">
            <p className="font-medium text-label">Used by {quotedList(usedBy)}.</p>
            <p className="text-secondary">Remove it anyway and they show as Broken until you edit them.</p>
          </div>
        ) : (
          remove.error && (
            <p role="alert" className="t-callout mb-3 text-red">
              {blocked ? `Used by ${quotedList(conflict?.usedBy ?? [])}. Delete those combined datasets first.` : remove.error.message}
            </p>
          )
        )}
        <div className="flex justify-end gap-2 pt-2">
          <Button onClick={() => setRemoving(null)} disabled={remove.isPending}>
            {blocked ? "Close" : "Cancel"}
          </Button>
          {!blocked && (
            <Button
              variant="destructive"
              onClick={() => removing && remove.mutate({ name: removing.name, force: !!usedBy })}
              disabled={remove.isPending}
            >
              {remove.isPending ? "Removing…" : "Remove"}
            </Button>
          )}
        </div>
      </Sheet>
    </section>
  );
}

function SourceGroup({
  source,
  inspected,
  onInspect,
  onReconnect,
  onRefresh,
  onRemove,
}: {
  source: SourceOut;
  inspected: { source: string; table: string } | null;
  onInspect: (table: string) => void;
  onReconnect: () => void;
  onRefresh: () => void;
  onRemove: () => void;
}) {
  const unavailable = source.status === "unavailable";
  const items: MenuItem[] = [
    { label: "Refresh schema", icon: <RefreshCw {...ICON} />, onSelect: onRefresh },
    { label: "Remove", icon: <Trash2 {...ICON} />, destructive: true, onSelect: onRemove },
  ];
  return (
    <ContextMenuArea items={items}>
      <div className="group">
        <div className="flex h-[22px] min-w-0 items-center gap-1.5 pr-0.5 pl-2.5 text-[12px] leading-4">
          {/* The same colours as the source chips on the data map: files green, databases blue. */}
          {source.kind === "database" ? (
            <Database aria-hidden="true" size={12} strokeWidth={2} className="shrink-0 text-accent" />
          ) : (
            <FileSpreadsheet aria-hidden="true" size={12} strokeWidth={2} className="shrink-0 text-green" />
          )}
          <span className="truncate font-medium text-secondary" title={source.dialect ? `${source.name} · ${source.dialect}` : source.name}>
            {source.name}
          </span>
          {unavailable && (
            <>
              <span className="shrink-0 text-tertiary" title={source.error ?? undefined}>
                Unavailable
              </span>
              <button type="button" onClick={onReconnect} className="shrink-0 font-medium text-accent hover:underline">
                Reconnect
              </button>
            </>
          )}
          <Menu items={items}>
            <button
              type="button"
              aria-label={`Options for ${source.name}`}
              className="ml-auto inline-flex size-[22px] shrink-0 items-center justify-center rounded-[6px] text-tertiary opacity-0 transition-opacity duration-100 group-hover:opacity-100 hover:bg-black/6 hover:text-label focus-visible:opacity-100 data-[state=open]:opacity-100 dark:hover:bg-white/10 [@media(hover:none)]:opacity-100"
            >
              <Ellipsis {...ICON} />
            </button>
          </Menu>
        </div>
        {source.tables.map((t) => (
          <SidebarItem
            key={t.name}
            title={t.original_name ?? t.name}
            active={inspected?.source === source.name && inspected.table === t.name}
            trailing={t.row_count != null ? t.row_count.toLocaleString() : undefined}
            onClick={() => onInspect(t.name)}
            disabled={unavailable}
            className="disabled:opacity-50"
          >
            {t.name}
          </SidebarItem>
        ))}
      </div>
    </ContextMenuArea>
  );
}
