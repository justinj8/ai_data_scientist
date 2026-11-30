import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Database, Ellipsis, FlaskConical, Plus, RefreshCw, Trash2, Upload } from "lucide-react";
import { useRef, useState } from "react";
import { api } from "../api/client";
import type { LoadReport, SourceOut } from "../api/types";
import { ConnectionDialog } from "../features/data/ConnectionDialog";
import { useWorkspaceStore, useWorkspaceStoreApi } from "../state/workspaces";
import { Button } from "../ui/Button";
import { ContextMenuArea, Menu, type MenuItem } from "../ui/Menu";
import { Sheet } from "../ui/Sheet";
import { Spinner } from "../ui/Spinner";
import { SectionHeader, SidebarItem } from "./SidebarItem";

const ICON = { size: 16, strokeWidth: 1.75 } as const;

export function DataSection({ wid, onNavigate }: { wid: string; onNavigate?: () => void }) {
  const qc = useQueryClient();
  const store = useWorkspaceStoreApi();
  const inspected = useWorkspaceStore((s) => s.workspaces[wid]?.inspector ?? null);
  const fileInput = useRef<HTMLInputElement>(null);
  const [connectOpen, setConnectOpen] = useState(false);
  const [reconnecting, setReconnecting] = useState<SourceOut | null>(null);
  const [removing, setRemoving] = useState<SourceOut | null>(null);
  const [dragging, setDragging] = useState(false);
  const [warnings, setWarnings] = useState<string[]>([]);

  const schema = useQuery({ queryKey: ["schema", wid], queryFn: () => api.getSchema(wid) });
  const refresh = () => qc.invalidateQueries({ queryKey: ["schema", wid] });
  const sources = schema.data?.sources ?? [];

  const upload = useMutation({
    mutationFn: async (files: File[]) => {
      const out: LoadReport[] = [];
      for (const f of files) out.push(...(await api.uploadFile(wid, f)).tables);
      return out;
    },
    onMutate: () => setWarnings([]),
    onSuccess: (r) => setWarnings(r.flatMap((t) => t.warnings.map((w) => `${t.table}: ${w}`))),
    onSettled: refresh,
  });
  const sample = useMutation({ mutationFn: () => api.loadSample(wid), onSettled: refresh });
  const remove = useMutation({
    mutationFn: (name: string) => api.removeSource(wid, name),
    onSuccess: (_r, name) => {
      if (inspected?.source === name) store.dispatch(wid, { type: "inspect", target: null });
      setRemoving(null);
    },
    onSettled: refresh,
  });
  const busy = upload.isPending || sample.isPending;
  const error = upload.error ?? sample.error ?? schema.error;

  const addItems = [
    { label: "Upload files", icon: <Upload {...ICON} />, onSelect: () => fileInput.current?.click() },
    { label: "Connect a database", icon: <Database {...ICON} />, onSelect: () => setConnectOpen(true) },
    { label: "Load sample data", icon: <FlaskConical {...ICON} />, onSelect: () => sample.mutate() },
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
        if (files.length) upload.mutate(files);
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
      <input
        ref={fileInput}
        type="file"
        accept=".csv,.xlsx"
        multiple
        hidden
        onChange={(e) => {
          const files = Array.from(e.target.files ?? []);
          e.target.value = "";
          if (files.length) upload.mutate(files);
        }}
      />

      <div className="mt-0.5 space-y-2">
        {sources.map((src) => (
          <SourceGroup
            key={src.name}
            source={src}
            inspected={inspected}
            onInspect={(table) => {
              store.dispatch(wid, { type: "inspect", target: { source: src.name, table } });
              onNavigate?.();
            }}
            onReconnect={() => setReconnecting(src)}
            onRefresh={() => void refresh()}
            onRemove={() => {
              remove.reset();
              setRemoving(src);
            }}
          />
        ))}
        {!schema.isLoading && sources.length === 0 && !busy && (
          <p className="px-2.5 py-1 text-[12px] leading-4 text-tertiary">Add files, a database or the sample data with +.</p>
        )}
        {busy && (
          <p className="flex items-center gap-2 px-2.5 py-1 text-[12px] text-tertiary">
            <Spinner size={12} label="Loading data" /> {upload.isPending ? "Loading files…" : "Loading sample data…"}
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

      <ConnectionDialog open={connectOpen} onClose={() => setConnectOpen(false)} sessionId={wid} taken={sources.map((s) => s.name)} />
      <ReconnectSheet wid={wid} source={reconnecting} onClose={() => setReconnecting(null)} />
      <Sheet
        open={removing !== null}
        onOpenChange={(o) => !o && !remove.isPending && setRemoving(null)}
        title={removing ? `Remove ${removing.name}?` : "Remove"}
        description="Its tables leave this workspace."
      >
        {remove.error && (
          <p role="alert" className="t-callout mb-3 text-red">
            {remove.error.message}
          </p>
        )}
        <div className="flex justify-end gap-2 pt-2">
          <Button onClick={() => setRemoving(null)} disabled={remove.isPending}>
            Cancel
          </Button>
          <Button variant="destructive" onClick={() => removing && remove.mutate(removing.name)} disabled={remove.isPending}>
            {remove.isPending ? "Removing…" : "Remove"}
          </Button>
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
          <span className="truncate text-secondary" title={source.dialect ? `${source.name} · ${source.dialect}` : source.name}>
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

function ReconnectSheet({ wid, source, onClose }: { wid: string; source: SourceOut | null; onClose: () => void }) {
  const qc = useQueryClient();
  const [password, setPassword] = useState("");
  const reconnect = useMutation({
    mutationFn: () => api.reconnectSource(wid, source!.name, password || undefined),
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: ["schema", wid] });
      close();
    },
  });
  const close = () => {
    setPassword("");
    reconnect.reset();
    onClose();
  };
  return (
    <Sheet
      open={source !== null}
      onOpenChange={(o) => !o && !reconnect.isPending && close()}
      title={source ? `Reconnect ${source.name}` : "Reconnect"}
      description="Enter the password if it changed, or leave it empty to try the saved settings again."
    >
      <form
        onSubmit={(e) => {
          e.preventDefault();
          reconnect.mutate();
        }}
        className="space-y-4"
      >
        {source?.error && (
          <p className="t-callout rounded-control bg-fill px-3 py-2 text-secondary">{source.error}</p>
        )}
        <label className="block">
          <span className="t-caption mb-1 block text-secondary">Password</span>
          <input
            type="password"
            autoComplete="off"
            value={password}
            onChange={(e) => setPassword(e.target.value)}
            className="t-body w-full rounded-control bg-surface px-3 py-1.5 text-label outline-none hairline focus:shadow-[0_0_0_3px_color-mix(in_srgb,var(--accent)_30%,transparent)]"
          />
        </label>
        {reconnect.error && (
          <p role="alert" className="t-callout text-red">
            {reconnect.error.message}
          </p>
        )}
        <div className="flex justify-end gap-2">
          <Button onClick={close} disabled={reconnect.isPending}>
            Cancel
          </Button>
          <Button type="submit" variant="primary" disabled={reconnect.isPending}>
            {reconnect.isPending ? "Reconnecting…" : "Reconnect"}
          </Button>
        </div>
      </form>
    </Sheet>
  );
}
