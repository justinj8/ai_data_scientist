import {
  closestCenter,
  DndContext,
  KeyboardSensor,
  PointerSensor,
  useSensor,
  useSensors,
  type Announcements,
  type DragEndEvent,
  type UniqueIdentifier,
} from "@dnd-kit/core";
import { SortableContext, type SortingStrategy } from "@dnd-kit/sortable";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useMemo, useRef } from "react";
import { toast } from "sonner";
import { api } from "../../api/client";
import type { Insight } from "../../api/types";
import { useWorkspaceStore, useWorkspaceStoreApi } from "../../state/workspaces";
import { Button } from "../../ui/Button";
import { useReducedMotionSafe } from "../../ui/motion";
import { Shimmer } from "../../ui/Shimmer";
import type { ViewProps } from "../../shell/views";
import { BoardCard } from "./BoardCard";
import { ExportMenu } from "./ExportMenu";
import { CARD_GAP, cardDomId } from "./layout";
import { boardKeyboardCoordinates, reorder } from "./reorder";

type Board = { insights: Insight[] };

/** How long a card opened from elsewhere keeps its accent ring. */
const FLASH_MS = 1000;

// Masonry columns reflow as a whole, so cards stay put while one is dragged and move once it drops.
const stayPut: SortingStrategy = () => null;

const MASONRY = { columns: "320px", columnGap: CARD_GAP } as const;

const INSTRUCTIONS = {
  draggable:
    "To pick up a card, press Space or Enter. Use the arrow keys to move it to another position. Press Space or Enter again to drop it, or Escape to cancel.",
};

/** The pinned charts, tables, answers and findings, in a masonry grid you can reorder, annotate and export. */
export default function BoardView({ wid }: ViewProps) {
  const qc = useQueryClient();
  const store = useWorkspaceStoreApi();
  const { reduced } = useReducedMotionSafe();
  const key = useMemo(() => ["insights", wid] as const, [wid]);
  const query = useQuery({ queryKey: key, queryFn: () => api.getInsights(wid) });
  const items = useMemo(() => query.data?.insights ?? [], [query.data]);
  const ids = useMemo(() => items.map((i) => i.id), [items]);
  const heading = useRef<HTMLHeadingElement>(null);

  const refresh = () => qc.invalidateQueries({ queryKey: key });

  /** Write the board to the cache now; return what was there so a failed save can put it back. */
  const setBoard = (next: Insight[]): Board | undefined => {
    void qc.cancelQueries({ queryKey: key });
    const before = qc.getQueryData<Board>(key);
    qc.setQueryData<Board>(key, { insights: next.map((ins, order) => ({ ...ins, order })) });
    return before;
  };
  const restore = (before: Board | undefined) => {
    if (before) qc.setQueryData(key, before);
  };

  // --- reordering -----------------------------------------------------------------------------------
  const sensors = useSensors(
    useSensor(PointerSensor, { activationConstraint: { distance: 6 } }),
    useSensor(KeyboardSensor, { coordinateGetter: boardKeyboardCoordinates }),
  );
  // The order as it was when the drag began, so announcements count positions from where the card started.
  const dragIds = useRef<string[]>([]);
  const titleOf = (id: UniqueIdentifier) => items.find((i) => i.id === id)?.title ?? "Card";
  const position = (id: UniqueIdentifier) => `position ${dragIds.current.indexOf(String(id)) + 1} of ${dragIds.current.length}`;
  const announcements: Announcements = {
    onDragStart: ({ active }) => `Picked up ${titleOf(active.id)}, in ${position(active.id)}.`,
    onDragOver: ({ active, over }) =>
      over ? `${titleOf(active.id)} will move to ${position(over.id)}.` : `${titleOf(active.id)} is not over a position.`,
    onDragEnd: ({ active, over }) =>
      over ? `${titleOf(active.id)} moved to ${position(over.id)}.` : `${titleOf(active.id)} stayed in ${position(active.id)}.`,
    onDragCancel: ({ active }) => `Move cancelled. ${titleOf(active.id)} stayed in ${position(active.id)}.`,
  };

  const onDragStart = () => {
    dragIds.current = ids;
  };

  const onDragEnd = ({ active, over }: DragEndEvent) => {
    if (!over) return;
    const next = reorder(ids, String(active.id), String(over.id));
    if (next === ids) return;
    const byId = new Map(items.map((i) => [i.id, i]));
    const before = setBoard(next.map((id) => byId.get(id)!));
    api
      .reorderInsights(wid, next)
      .catch(() => {
        restore(before);
        toast.error("Couldn't save the new order.");
      })
      .finally(() => void refresh());
  };

  // --- editing --------------------------------------------------------------------------------------
  const patch = async (id: string, change: { title?: string; note?: string }) => {
    const before = setBoard(items.map((i) => (i.id === id ? { ...i, ...change } : i)));
    try {
      await api.patchInsight(wid, id, change);
    } catch {
      restore(before);
      toast.error(change.title !== undefined ? "Couldn't rename the card." : "Couldn't save the note.");
    } finally {
      void refresh();
    }
  };

  // --- removing, with Undo --------------------------------------------------------------------------
  const undo = async (removed: Insight, index: number) => {
    try {
      const created = await api.createInsight(wid, {
        title: removed.title,
        block: removed.block,
        note: removed.note ?? null,
        question_id: removed.question_id ?? null,
      });
      // A new card goes to the end; put it back where it was, among whatever is on the board now.
      const current = (await api.getInsights(wid)).insights.map((i) => i.id).filter((id) => id !== created.id);
      current.splice(Math.min(index, current.length), 0, created.id);
      await api.reorderInsights(wid, current);
    } catch {
      toast.error("Couldn't put the card back.");
    } finally {
      void refresh();
    }
  };

  const remove = async (removed: Insight) => {
    const index = items.findIndex((i) => i.id === removed.id);
    const before = setBoard(items.filter((i) => i.id !== removed.id));
    // The card and its menu are gone; keep keyboard focus on the board rather than the page body.
    requestAnimationFrame(() => {
      if (!document.activeElement || document.activeElement === document.body) heading.current?.focus();
    });
    try {
      await api.deleteInsight(wid, removed.id);
    } catch {
      restore(before);
      toast.error("Couldn't remove the card.");
      return;
    } finally {
      void refresh();
    }
    toast("Removed from Board", { action: { label: "Undo", onClick: () => void undo(removed, index) } });
  };

  // --- focus from the sidebar or a pin toast ------------------------------------------------------
  const focus = useWorkspaceStore((s) => s.workspaces[wid]?.focusInsight ?? null);
  const present = focus !== null && ids.includes(focus);
  const settled = query.isSuccess && !query.isFetching;
  useEffect(() => {
    if (focus === null) return;
    if (!present) {
      // Still loading a just-pinned card: wait. Gone for good: let go of the focus.
      if (settled) store.dispatch(wid, { type: "focus", insightId: null });
      return;
    }
    document.getElementById(cardDomId(focus))?.scrollIntoView?.({ block: "center", behavior: reduced ? "auto" : "smooth" });
    // Keep the focus (and so the ring) for the whole flash, then clear it.
    const timer = setTimeout(() => store.dispatch(wid, { type: "focus", insightId: null }), FLASH_MS);
    return () => clearTimeout(timer);
  }, [focus, present, settled, reduced, store, wid]);

  // --- render -------------------------------------------------------------------------------------
  const orderKey = ids.join(",");

  return (
    <div className="pt-7">
      <header className="mb-5 flex items-center gap-3">
        <h1 ref={heading} tabIndex={-1} className="t-title m-0 text-label outline-none">
          Board
        </h1>
        {items.length > 0 && (
          <span className="text-[13px] leading-[18px] text-tertiary tabular-nums">
            {items.length === 1 ? "1 item" : `${items.length} items`}
          </span>
        )}
        <div className="ml-auto">
          <ExportMenu wid={wid} />
        </div>
      </header>

      {query.isPending ? (
        <div style={MASONRY} aria-hidden="true">
          {[180, 260, 140].map((h, i) => (
            <Shimmer key={i} className="mb-4 rounded-card" style={{ height: h, breakInside: "avoid" }} />
          ))}
        </div>
      ) : query.isError ? (
        <div className="flex flex-col items-start gap-3 py-10">
          <p role="alert" className="t-callout m-0 text-red">
            Couldn't load the board. {query.error.message}
          </p>
          <Button size="sm" onClick={() => void query.refetch()}>
            Try again
          </Button>
        </div>
      ) : items.length === 0 ? (
        <Empty wid={wid} />
      ) : (
        <DndContext
          sensors={sensors}
          collisionDetection={closestCenter}
          accessibility={{ announcements, screenReaderInstructions: INSTRUCTIONS }}
          onDragStart={onDragStart}
          onDragEnd={onDragEnd}
        >
          <SortableContext items={ids} strategy={stayPut}>
            <div style={MASONRY}>
              {items.map((ins, i) => (
                <BoardCard
                  key={ins.id}
                  insight={ins}
                  index={i}
                  orderKey={orderKey}
                  flash={focus === ins.id}
                  onRename={(title) => void patch(ins.id, { title })}
                  onNote={(note) => void patch(ins.id, { note })}
                  onRemove={() => void remove(ins)}
                />
              ))}
            </div>
          </SortableContext>
        </DndContext>
      )}
    </div>
  );
}

function Empty({ wid }: { wid: string }) {
  const store = useWorkspaceStoreApi();
  const go = (view: "briefing" | "dashboard" | "ask") => store.dispatch(wid, { type: "view", view });
  return (
    <div className="flex flex-col items-center px-4 pt-[9vh] text-center">
      <BoardSketch />
      <h2 className="t-heading mt-7 mb-0 text-[20px] leading-[26px] text-label">Nothing pinned yet</h2>
      <p className="t-body mt-1.5 mb-0 max-w-[380px] text-pretty text-secondary">
        Pin a finding, a dashboard chart or an answer, and it lands here to arrange and export.
      </p>
      <div className="mt-5 flex flex-wrap justify-center gap-2">
        <Button size="sm" variant="secondary" onClick={() => go("briefing")}>
          Open Briefing
        </Button>
        <Button size="sm" variant="secondary" onClick={() => go("dashboard")}>
          Open Dashboard
        </Button>
        <Button size="sm" variant="secondary" onClick={() => go("ask")}>
          Ask a question
        </Button>
      </div>
    </div>
  );
}

/** A faint drawing of a board: a number tile, a line chart and a bar chart, in dashed outline. */
function BoardSketch() {
  const tile = "rounded-[12px] border border-dashed border-[color-mix(in_srgb,var(--tertiary)_55%,transparent)]";
  return (
    <div aria-hidden="true" className="grid w-[300px] grid-cols-[1fr_1.4fr] grid-rows-[64px_64px] gap-2.5 text-tertiary">
      <div className={`${tile} flex flex-col items-start justify-end p-2.5`}>
        <span className="h-1.5 w-8 rounded-full bg-current opacity-40" />
        <span className="mt-1.5 h-3 w-14 rounded-full bg-current opacity-60" />
      </div>
      <div className={`${tile} row-span-2 flex items-end p-3`}>
        <svg viewBox="0 0 100 60" className="h-full w-full" fill="none">
          <path d="M2 50 22 38 40 44 60 20 80 26 98 8" stroke="var(--accent)" strokeOpacity="0.55" strokeWidth="2.2" strokeLinecap="round" strokeLinejoin="round" />
          <path d="M2 50 22 38 40 44 60 20 80 26 98 8V60H2Z" fill="var(--accent)" fillOpacity="0.08" />
        </svg>
      </div>
      <div className={`${tile} flex items-end gap-1.5 p-2.5`}>
        {[55, 80, 40, 65].map((h, i) => (
          <span key={i} className="w-full rounded-[3px] bg-current opacity-45" style={{ height: `${h}%` }} />
        ))}
      </div>
    </div>
  );
}
