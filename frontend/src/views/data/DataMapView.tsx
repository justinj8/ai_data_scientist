import { MapSummary } from "./MapSummary";
import {
  DndContext,
  DragOverlay,
  PointerSensor,
  pointerWithin,
  useSensor,
  useSensors,
  type Announcements,
  type CollisionDetection,
  type DragEndEvent,
  type DragMoveEvent,
  type DragStartEvent,
} from "@dnd-kit/core";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Database, Upload } from "lucide-react";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { toast } from "sonner";
import { api } from "../../api/client";
import type { DataMap, DatasetOut, MapCard, Ref } from "../../api/types";
import type { ViewProps } from "../../shell/views";
import { useDataActions } from "../../shell/useDataActions";
import { useWorkspaceStoreApi } from "../../state/workspaces";
import { Button } from "../../ui/Button";
import { Sheet } from "../../ui/Sheet";
import { Shimmer } from "../../ui/Shimmer";
import { dialectLabel, refKey, useCatalog, type ChipTone } from "../combine/catalog";
import { deleteDescription, refreshFailure } from "../combine/describe";
import { recipeSummary, refLabel } from "../combine/recipe";
import { useRenameDataset } from "../combine/rename";
import { autoLayout, canvasSize, CARD_W, cardKey, columnAnchorY, endpointKey, type Point, type Positions } from "./layout";
import { LinkPopover, type LinkDraft } from "./LinkPopover";
import { Links } from "./Links";
import { SourceCard, type DragData } from "./SourceCard";

export const LAYOUT_SAVE_MS = 500;

const refOf = (c: MapCard): Ref | null =>
  c.kind === "combined" ? (c.dataset_id ? { dataset: c.dataset_id } : null) : { source: c.source, table: c.table };

/** Column drags land only on columns; card drags only on other cards. */
const collide: CollisionDetection = (args) => {
  const want = (args.active.data.current as DragData | undefined)?.type;
  return pointerWithin(args).filter((hit) => {
    const target = args.droppableContainers.find((c) => c.id === hit.id)?.data.current as DragData | undefined;
    if (!target || target.type !== want) return false;
    return target.key !== (args.active.data.current as DragData).key;
  });
};

/**
 * The Data tab: every table as a card on a calm canvas. Drag a column onto a matching column of another card to
 * combine them, a card onto a card to stack them; combined datasets sit in purple on the right, linked to their
 * inputs. Everything also works without dragging: "Combine with…" on each card, and lines are buttons.
 */
export default function DataMapView({ wid }: ViewProps) {
  const store = useWorkspaceStoreApi();
  const qc = useQueryClient();
  const map = useQuery({ queryKey: ["datamap", wid], queryFn: () => api.getDataMap(wid) });
  const catalog = useCatalog(wid);
  const actions = useDataActions(wid);
  const cards = useMemo(() => map.data?.cards ?? [], [map.data]);
  const links = useMemo(() => map.data?.links ?? [], [map.data]);
  const byKey = useMemo(() => new Map(cards.map((c) => [cardKey(c), c])), [cards]);

  // Positions: the saved layout, cards moved here since, and the automatic layout for the rest.
  const [moved, setMoved] = useState<Positions>({});
  const [expanded, setExpanded] = useState<ReadonlySet<string>>(() => new Set());
  const saved = useMemo(() => {
    const out: Positions = {};
    for (const [k, [x, y]] of Object.entries(map.data?.layout.positions ?? {})) out[k] = { x, y };
    return { ...out, ...moved };
  }, [map.data, moved]);
  const placed = useMemo(() => autoLayout(cards, links, saved, expanded), [cards, links, saved, expanded]);

  // A card being dragged follows the pointer, and its lines with it.
  const [drag, setDrag] = useState<{ key: string; dx: number; dy: number } | null>(null);
  const [dragging, setDragging] = useState<DragData | null>(null);
  const positions = useMemo(() => {
    if (!drag || !placed[drag.key]) return placed;
    const p = placed[drag.key];
    return { ...placed, [drag.key]: { x: p.x + drag.dx, y: p.y + drag.dy } };
  }, [placed, drag]);
  const size = canvasSize(cards, positions, expanded);

  // The layout is saved 500 ms after the last move (and straight away if the tab closes first).
  const pending = useRef<Record<string, [number, number]> | null>(null);
  const timer = useRef<ReturnType<typeof setTimeout> | undefined>(undefined);
  const flush = useCallback(() => {
    clearTimeout(timer.current);
    const positions = pending.current;
    pending.current = null;
    if (!positions) return;
    qc.setQueryData<DataMap>(["datamap", wid], (old) => (old ? { ...old, layout: { ...old.layout, positions } } : old));
    api.saveDataMapLayout(wid, positions).catch((e: Error) => toast(`Couldn't save the map layout: ${e.message}`));
  }, [qc, wid]);
  useEffect(() => flush, [flush]);
  const moveCard = (key: string, to: Point) => {
    const next = { ...saved, [key]: to };
    setMoved((m) => ({ ...m, [key]: to }));
    const out: Record<string, [number, number]> = {};
    for (const [k, p] of Object.entries(next)) if (byKey.has(k)) out[k] = [Math.round(p.x), Math.round(p.y)];
    pending.current = out;
    clearTimeout(timer.current);
    timer.current = setTimeout(flush, LAYOUT_SAVE_MS);
  };

  // The popover: opened by a drop or a line, anchored in the viewport (it stays put while the canvas scrolls).
  const viewportRef = useRef<HTMLDivElement>(null);
  const scrollRef = useRef<HTMLDivElement>(null);
  type Editor = { draft: LinkDraft; anchor: Point; viewport: { width: number; height: number }; n: number };
  const [editor, setEditor] = useState<Editor | null>(null);
  const open = (draft: LinkDraft, at: Point) => {
    const s = scrollRef.current;
    const v = viewportRef.current;
    setEditor((prev) => ({
      draft,
      anchor: { x: at.x - (s?.scrollLeft ?? 0), y: at.y - (s?.scrollTop ?? 0) },
      // jsdom (and a hidden tab) measure 0: fall back to a typical window
      viewport: { width: v?.clientWidth || 900, height: v?.clientHeight || 640 },
      n: (prev?.n ?? 0) + 1,
    }));
  };
  const close = useCallback(() => setEditor(null), []);

  // What screen readers hear during a drag: table and column names, never the internal drag ids.
  const dragName = (d: DragData | undefined) => {
    if (!d) return "the item";
    const table = byKey.get(d.key)?.name ?? d.key;
    return d.type === "column" ? `${d.column} in ${table}` : table;
  };
  const named = (x: { data: { current?: unknown } } | null) => dragName(x?.data.current as DragData | undefined);
  const announcements: Announcements = {
    onDragStart: ({ active }) => `Picked up ${named(active)}.`,
    onDragOver: ({ active, over }) => (over ? `${named(active)} is over ${named(over)}.` : `${named(active)} is no longer over a table.`),
    onDragEnd: ({ active, over }) => (over ? `Dropped ${named(active)} on ${named(over)}.` : `Dropped ${named(active)}.`),
    onDragCancel: ({ active }) => `Stopped dragging ${named(active)}.`,
  };
  const screenReaderInstructions = {
    draggable: "Drag a column onto a column of another table to combine them, or use Combine with… on the table.",
  };

  const sensors = useSensors(useSensor(PointerSensor, { activationConstraint: { distance: 4 } }));
  const onDragStart = (e: DragStartEvent) => setDragging((e.active.data.current as DragData | undefined) ?? null);
  const onDragMove = (e: DragMoveEvent) => {
    const a = e.active.data.current as DragData | undefined;
    if (a?.type === "card") setDrag({ key: a.key, dx: e.delta.x, dy: e.delta.y });
  };
  const onDragEnd = (e: DragEndEvent) => {
    setDrag(null);
    setDragging(null);
    const a = e.active.data.current as DragData | undefined;
    const o = e.over?.data.current as DragData | undefined;
    if (!a) return;
    const from = byKey.get(a.key);
    const to = o ? byKey.get(o.key) : undefined;
    const fromRef = from && refOf(from);
    const toRef = to && refOf(to);
    if (a.type === "card") {
      if (o?.type === "card" && o.key !== a.key && fromRef && toRef) {
        const p = positions[o.key];
        open({ mode: "stack", refs: [fromRef, toRef] }, { x: p.x + CARD_W, y: p.y });
        return;
      }
      const p = placed[a.key];
      if (!p || (!e.delta.x && !e.delta.y)) return;
      moveCard(a.key, { x: Math.max(0, Math.round(p.x + e.delta.x)), y: Math.max(0, Math.round(p.y + e.delta.y)) });
      return;
    }
    if (o?.type === "column" && a.type === "column" && o.key !== a.key && fromRef && toRef && to) {
      const p = positions[o.key];
      open(
        { mode: "join", left: fromRef, right: toRef, pair: { left: a.column, right: o.column } },
        { x: p.x + CARD_W, y: p.y + columnAnchorY(to, o.column, expanded.has(o.key)) },
      );
    }
  };
  const onDragCancel = () => {
    setDrag(null);
    setDragging(null);
  };

  const invalidate = () => {
    for (const key of [["datamap", wid], ["datasets", wid], ["schema", wid], ["briefing", wid]]) void qc.invalidateQueries({ queryKey: key });
  };
  // Refresh pulls a dataset's database inputs again (a database card refreshes the datasets that read it).
  // A pull that fails keeps the old snapshot and notes the error on it: say so rather than nothing.
  const refresh = useMutation({
    mutationFn: async ({ ids }: { key: string; ids: string[] }) => {
      const out: DatasetOut[] = [];
      for (const id of ids) out.push(...(await api.refreshDataset(wid, id)).datasets);
      return out;
    },
    onSuccess: (out) => {
      const failed = refreshFailure(out);
      if (failed) toast(failed);
    },
    onError: (e: Error) => toast(`Couldn't refresh: ${e.message}`),
    onSettled: invalidate,
  });
  const datasetsReading = (key: string) => [...new Set(links.filter((l) => l.kind === "input" && endpointKey(l.from) === key).map((l) => l.dataset_id))];
  const datasetOf = (id: string) => catalog.datasets?.find((d) => d.id === id);
  const rename = useRenameDataset(wid);
  const [deleting, setDeleting] = useState<MapCard | null>(null);
  const remove = useMutation({
    mutationFn: (c: MapCard) => api.deleteDataset(wid, c.dataset_id!),
    onSuccess: (_r, c) => {
      const inspected = store.getWorkspace(wid).inspector;
      if (inspected?.source === c.source && inspected.table === c.table) store.dispatch(wid, { type: "inspect", target: null });
      if (editor?.draft.mode === "edit" && editor.draft.datasetId === c.dataset_id) close();
      setDeleting(null);
    },
    onSettled: invalidate,
  });

  const chipOf = (c: MapCard): { label: string; tone: ChipTone } => {
    if (c.kind === "combined") return { label: "Combined", tone: "combined" };
    const ref = refOf(c);
    const option = ref ? catalog.options.find((o) => o.key === refKey(ref)) : undefined;
    if (option) return { label: option.chip, tone: option.tone };
    return c.kind === "file" ? { label: "File", tone: "file" } : { label: dialectLabel(c.dialect), tone: "database" };
  };
  const snapshotFor = (refs: Ref[]): string | null => {
    const times: string[] = [];
    for (const r of refs) {
      const c = cards.find((x) => (x.kind === "combined" ? "dataset" in r && r.dataset === x.dataset_id : "source" in r && r.source === x.source && r.table === x.table));
      if (c?.snapshot && c.kind !== "file") times.push(c.snapshot.taken_at);
    }
    return times.sort()[0] ?? null;
  };
  const nameOf = (id: string) => cards.find((c) => c.dataset_id === id)?.name ?? datasetOf(id)?.name ?? "Combined data";
  const columnDrag = dragging?.type === "column" ? dragging : null;

  if (map.isLoading) {
    return (
      <div className="relative h-full p-8" aria-label="Loading the data map">
        <div className="flex gap-24">
          {[0, 1, 2].map((i) => (
            <div key={i} className="space-y-6">
              <Shimmer className="h-48 rounded-card" style={{ width: CARD_W }} />
              <Shimmer className="h-32 rounded-card" style={{ width: CARD_W }} />
            </div>
          ))}
        </div>
      </div>
    );
  }
  if (map.error) {
    return (
      <div role="alert" className="flex h-full flex-col items-center justify-center gap-3 px-6 text-center">
        <p className="t-callout text-secondary">Couldn't load the data map: {map.error.message}</p>
        <Button onClick={() => void map.refetch()}>Try again</Button>
      </div>
    );
  }

  return (
    <div ref={viewportRef} className="relative h-full min-h-[320px]">
      {actions.host}
      <MapSummary cards={cards} links={links} />
      <div ref={scrollRef} className="absolute inset-0 overflow-auto">
        <DndContext
          sensors={sensors}
          collisionDetection={collide}
          accessibility={{ announcements, screenReaderInstructions }}
          onDragStart={onDragStart}
          onDragMove={onDragMove}
          onDragEnd={onDragEnd}
          onDragCancel={onDragCancel}
        >
          <div
            className="relative"
            style={{ width: size.width, height: size.height, minWidth: "100%", minHeight: "100%" }}
            onPointerDown={(e) => {
              if (e.target === e.currentTarget) close();
            }}
          >
            {cards.map((c) => {
              const key = cardKey(c);
              const ref = refOf(c);
              const readers = c.kind === "database" ? datasetsReading(key) : [];
              const ds = c.dataset_id ? datasetOf(c.dataset_id) : undefined;
              return (
                <SourceCard
                  key={key}
                  card={c}
                  chip={chipOf(c)}
                  pos={positions[key] ?? { x: 0, y: 0 }}
                  expanded={expanded.has(key)}
                  lifted={drag?.key === key}
                  dropping={!!columnDrag && columnDrag.key !== key}
                  onToggleExpand={() =>
                    setExpanded((s) => {
                      const next = new Set(s);
                      if (!next.delete(key)) next.add(key);
                      return next;
                    })
                  }
                  onOpen={() => store.dispatch(wid, { type: "inspect", target: { source: c.source, table: c.table } })}
                  onCombineWith={() => ref && actions.combine({ inputs: [{ ref, filter: [], summarize: null }] })}
                  onRefreshSnapshot={readers.length ? () => refresh.mutate({ key, ids: readers }) : undefined}
                  refreshing={refresh.isPending && refresh.variables?.key === key}
                  summary={ds && recipeSummary(ds, refLabel(catalog.datasets ?? []))}
                  dataset={
                    c.kind === "combined" && c.dataset_id
                      ? {
                          onEditInSheet: () => actions.combine({ datasetId: c.dataset_id! }),
                          onRefresh: () => refresh.mutate({ key, ids: [c.dataset_id!] }),
                          onRename: ds
                            ? (name) => rename.mutate({ ds, name }, { onError: (e: Error) => toast(`Couldn't rename: ${e.message}`) })
                            : undefined,
                          onDelete: () => {
                            remove.reset();
                            setDeleting(c);
                          },
                        }
                      : undefined
                  }
                />
              );
            })}
            <Links
              cards={byKey}
              links={links}
              positions={positions}
              expanded={expanded}
              datasetName={nameOf}
              active={editor?.draft.mode === "edit" ? editor.draft.datasetId : null}
              kindOf={(id) => datasetOf(id)?.recipe.kind}
              onEdit={(datasetId, at) => open({ mode: "edit", datasetId }, at)}
            />
          </div>
          <DragOverlay dropAnimation={null}>
            {columnDrag ? (
              <span className="inline-flex h-6 cursor-grabbing items-center rounded-full bg-accent px-2.5 text-[12px] font-medium whitespace-nowrap text-white shadow-[0_6px_18px_-6px_rgba(0,0,0,.35)]">
                {columnDrag.column}
              </span>
            ) : null}
          </DragOverlay>
        </DndContext>
      </div>

      {cards.length < 2 && (
        <div className="pointer-events-none absolute inset-0 flex items-center justify-center p-6">
          <div className="glass pointer-events-auto max-w-[340px] rounded-[var(--r-pane)] px-6 py-5 text-center">
            <p className="text-[15px] leading-5 font-semibold text-label">Add another source to combine data</p>
            <p className="mt-1.5 text-[13px] leading-[18px] text-secondary">
              Each table shows here as a card. Drag a column onto the matching column of another table to combine them.
            </p>
            <div className="mt-4 flex justify-center gap-2">
              <Button size="sm" onClick={actions.pickFiles}>
                <Upload size={13} strokeWidth={2} /> Upload files
              </Button>
              {actions.canConnect && (
                <Button size="sm" onClick={actions.openConnect}>
                  <Database size={13} strokeWidth={2} /> Connect a database
                </Button>
              )}
            </div>
          </div>
        </div>
      )}

      {editor && (
        <LinkPopover
          key={editor.n}
          wid={wid}
          draft={editor.draft}
          anchor={editor.anchor}
          viewport={editor.viewport}
          onClose={close}
          onOpenSheet={(prefill) => actions.combine(prefill)}
          snapshotFor={snapshotFor}
        />
      )}

      <Sheet
        open={deleting !== null}
        onOpenChange={(o) => !o && !remove.isPending && setDeleting(null)}
        title={deleting ? `Delete ${deleting.name}?` : "Delete"}
        description={deleteDescription({ id: deleting?.dataset_id ?? "" }, catalog.datasets ?? [])}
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
