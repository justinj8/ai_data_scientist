import { useSortable } from "@dnd-kit/sortable";
import { CSS } from "@dnd-kit/utilities";
import { Download, Ellipsis, GripVertical, Trash2 } from "lucide-react";
import { motion } from "motion/react";
import { lazy, Suspense, useRef, useState, type KeyboardEvent } from "react";
import { toast } from "sonner";
import type { Insight, UIBlock } from "../../api/types";
import { downloadCsv } from "../../components/csv";
import { DataTable } from "../../components/DataTable";
import { Markdown } from "../../components/Markdown";
import { IconButton } from "../../ui/IconButton";
import { Menu, type MenuItem } from "../../ui/Menu";
import { useReducedMotionSafe } from "../../ui/motion";
import { Shimmer } from "../../ui/Shimmer";
import { CARD_GAP, cardDomId } from "./layout";

// Plotly is large; load it only when the board has a chart.
const PlotlyChart = lazy(() => import("../../components/PlotlyChart").then((m) => ({ default: m.PlotlyChart })));

const ICON = { size: 16, strokeWidth: 1.75 } as const;
const CHART_HEIGHT = 240;

const SHADOW = {
  rest: "var(--glass-edge)",
  ring: "0 0 0 2px var(--accent), var(--glass-edge)",
  target: "0 0 0 2px color-mix(in srgb, var(--accent) 45%, transparent), var(--glass-edge)",
  lifted: "var(--glass-edge), var(--shadow-float)",
};

// dnd-kit's own settle animation would fight the layout animation that moves cards into place.
const noLayoutAnimation = () => false;

export type BoardCardProps = {
  insight: Insight;
  index: number;
  /** Changes whenever the board order does; cards animate into place only then (not on every drag frame). */
  orderKey: string;
  /** Briefly ring the card after it was opened from elsewhere (the sidebar, a pin toast). */
  flash: boolean;
  onRename: (title: string) => void;
  onNote: (note: string) => void;
  onRemove: () => void;
};

/** One pinned item: an editable title, its block, a note, a drag handle and a "…" menu. */
export function BoardCard({ insight, index, orderKey, flash, onRename, onNote, onRemove }: BoardCardProps) {
  const { reduced, transition: layoutTransition } = useReducedMotionSafe();
  const { attributes, listeners, setNodeRef, setActivatorNodeRef, transform, transition, isDragging, isOver, active } =
    useSortable({ id: insight.id, animateLayoutChanges: noLayoutAnimation, transition: reduced ? null : undefined });
  const body = useRef<HTMLDivElement>(null);
  const isChart = insight.block.type === "chart";
  const isTarget = isOver && active !== null && active.id !== insight.id;

  const download = async () => {
    const el = body.current;
    if (!el) return;
    try {
      const { downloadChartPng } = await import("../../components/PlotlyChart");
      await downloadChartPng(el, insight.title);
    } catch {
      toast.error("Couldn't download the chart.");
    }
  };

  const items: MenuItem[] = [
    ...(isChart ? [{ label: "Download PNG", icon: <Download {...ICON} aria-hidden="true" />, onSelect: () => void download() }] : []),
    ...(insight.block.type === "table"
      ? [{
          label: "Download CSV",
          icon: <Download {...ICON} aria-hidden="true" />,
          onSelect: () => {
            const b = insight.block;
            if (b.type === "table") downloadCsv(b.columns, b.rows, insight.title);
          },
        }]
      : []),
    { label: "Remove", icon: <Trash2 {...ICON} aria-hidden="true" />, destructive: true, onSelect: onRemove },
  ];

  const shadow = isDragging ? SHADOW.lifted : flash ? SHADOW.ring : isTarget ? SHADOW.target : SHADOW.rest;

  return (
    <div
      ref={setNodeRef}
      id={cardDomId(insight.id)}
      data-board-index={index}
      style={{
        transform: CSS.Translate.toString(transform),
        transition,
        breakInside: "avoid",
        paddingBottom: CARD_GAP,
        position: "relative",
        zIndex: isDragging ? 10 : undefined,
      }}
    >
      <motion.article
        layout="position"
        layoutDependency={orderKey}
        transition={layoutTransition}
        aria-label={insight.title}
        data-flash={flash || undefined}
        className="glass rounded-[20px] px-4 pt-3 pb-3.5 transition-[box-shadow] duration-200"
        style={{ boxShadow: shadow }}
      >
        <header className="flex items-start gap-1">
          <TitleField title={insight.title} onSave={onRename} />
          <div className="-mr-2 flex shrink-0 items-center text-tertiary">
            <IconButton
              ref={setActivatorNodeRef}
              label={`Reorder ${insight.title}`}
              className={`touch-none ${isDragging ? "cursor-grabbing" : "cursor-grab"}`}
              {...attributes}
              {...listeners}
            >
              <GripVertical {...ICON} aria-hidden="true" />
            </IconButton>
            <Menu items={items}>
              <IconButton label={`More actions for ${insight.title}`}>
                <Ellipsis {...ICON} aria-hidden="true" />
              </IconButton>
            </Menu>
          </div>
        </header>
        <div ref={body} className="mt-2">
          <BoardBlock block={insight.block} />
        </div>
        <NoteField note={insight.note ?? ""} onSave={onNote} />
      </motion.article>
    </div>
  );
}

/** The title, edited in place: Enter or leaving the field saves, Escape puts the old title back. */
function TitleField({ title, onSave }: { title: string; onSave: (title: string) => void }) {
  const [draft, setDraft] = useState<string | null>(null);
  const cancelled = useRef(false);

  const onKeyDown = (e: KeyboardEvent<HTMLInputElement>) => {
    if (e.key === "Enter") {
      e.preventDefault();
      e.currentTarget.blur();
    } else if (e.key === "Escape") {
      e.preventDefault();
      cancelled.current = true;
      e.currentTarget.blur();
    }
  };

  return (
    <input
      aria-label="Title"
      value={draft ?? title}
      maxLength={200}
      onFocus={() => setDraft(title)}
      onChange={(e) => setDraft(e.target.value)}
      onKeyDown={onKeyDown}
      onBlur={() => {
        const next = (draft ?? title).trim();
        if (!cancelled.current && next && next !== title) onSave(next);
        cancelled.current = false;
        setDraft(null);
      }}
      className="-ml-1.5 min-w-0 flex-1 truncate rounded-[6px] bg-transparent px-1.5 py-1 text-[15px] leading-5 font-semibold tracking-[-0.01em] text-label transition-colors duration-150 hover:bg-fill"
    />
  );
}

/** A free-text note under the block; it grows with its text and saves when you leave it. */
function NoteField({ note, onSave }: { note: string; onSave: (note: string) => void }) {
  const [draft, setDraft] = useState<string | null>(null);
  const cancelled = useRef(false);
  const grow = (el: HTMLTextAreaElement | null) => {
    if (!el) return;
    el.style.height = "auto";
    el.style.height = `${el.scrollHeight}px`;
  };
  return (
    <textarea
      ref={grow}
      aria-label="Note"
      placeholder="Add a note"
      rows={1}
      value={draft ?? note}
      onFocus={() => setDraft(note)}
      onChange={(e) => {
        setDraft(e.target.value);
        grow(e.target);
      }}
      onKeyDown={(e) => {
        if (e.key === "Escape") {
          e.preventDefault();
          cancelled.current = true;
          e.currentTarget.blur();
        }
      }}
      onBlur={() => {
        const next = draft ?? note;
        if (!cancelled.current && next !== note) onSave(next);
        cancelled.current = false;
        setDraft(null);
      }}
      className="-mx-1.5 mt-2 block w-[calc(100%+12px)] resize-none overflow-hidden rounded-[6px] bg-transparent px-1.5 py-1 text-[13.5px] leading-[19px] text-secondary transition-colors duration-150 placeholder:text-tertiary hover:bg-fill"
    />
  );
}

/** The pinned block itself: a chart, a table, numbers, an answer or other text. */
function BoardBlock({ block }: { block: UIBlock }) {
  switch (block.type) {
    case "chart":
      return (
        <figure className="m-0">
          <Suspense fallback={<Shimmer className="w-full" style={{ height: CHART_HEIGHT }} />}>
            <PlotlyChart figure={block.figure} height={CHART_HEIGHT} />
          </Suspense>
          {block.title && <figcaption className="sr-only">{block.title}</figcaption>}
        </figure>
      );
    case "table":
      return <DataTable block={block} maxHeight={260} />;
    case "metrics":
      return (
        <dl className="m-0 grid grid-cols-2 gap-x-5 gap-y-3">
          {block.items.map((m, i) => (
            <div key={`${m.label}-${i}`} className="min-w-0">
              <dt className="text-[12px] leading-4 text-tertiary">{m.label}</dt>
              <dd className="t-figure m-0 text-[22px] leading-6 text-label">{m.value}</dd>
              {m.detail && <dd className="m-0 text-[12px] leading-4 text-secondary">{m.detail}</dd>}
            </div>
          ))}
        </dl>
      );
    case "text":
      return block.format === "markdown" ? (
        <div className="max-h-[420px] overflow-auto text-[14px] leading-[20px] text-label [&_.prose-answer>:first-child]:mt-0">
          <Markdown text={block.text} />
        </div>
      ) : (
        <p className="m-0 max-h-[420px] overflow-auto text-[14px] leading-[20px] whitespace-pre-wrap text-label">{block.text}</p>
      );
    case "image":
      return <img src={`data:image/png;base64,${block.png_b64}`} alt="Chart from Python code" className="block max-w-full rounded-control" />;
    case "error":
      return (
        <p role="note" className="m-0 text-[13.5px] leading-[19px] text-red">
          {block.message}
        </p>
      );
  }
}
