import { useDraggable, useDroppable } from "@dnd-kit/core";
import { Ellipsis, Pencil, RefreshCw, Trash2, SquarePen } from "lucide-react";
import { useRef, useState, type RefObject } from "react";
import type { MapCard, MapColumn } from "../../api/types";
import { Menu, type MenuItem } from "../../ui/Menu";
import type { ChipTone } from "../combine/catalog";
import { focusRing } from "../combine/controls";
import { snapshotLabel } from "../combine/describe";
import { SourceChip } from "../combine/SourceChip";
import { BOTTOM_PAD, CARD_W, cardFooter, cardKey, FOOTER_H, HEADER_H, MAX_COLUMNS, MORE_H, ROW_H, type Point } from "./layout";

/** What a drag carries, and what a drop target is: a whole card, or one of its columns. */
export type DragData = { type: "card"; key: string } | { type: "column"; key: string; column: string };

// The hairline is the separator token: rgba(0,0,0,.08) in light, still visible in dark.
export const CARD_SHADOW = "0 0 0 .5px var(--separator), 0 8px 28px -12px rgba(0,0,0,.2)";
const LIFTED_SHADOW = "0 0 0 .5px var(--separator), 0 18px 40px -14px rgba(0,0,0,.3)";
const ICON = { size: 15, strokeWidth: 1.75 } as const;

export interface SourceCardProps {
  card: MapCard;
  chip: { label: string; tone: ChipTone };
  pos: Point;
  expanded: boolean;
  /** The card is being dragged (lifted above the others). */
  lifted: boolean;
  /** A column is being dragged from another card: this card's columns are drop targets. */
  dropping: boolean;
  onToggleExpand: () => void;
  onOpen: () => void;
  onCombineWith: () => void;
  /** Refresh the snapshot a database card shows (absent when no dataset reads it). */
  onRefreshSnapshot?: () => void;
  refreshing: boolean;
  /** What a combined dataset does, as its name's tooltip (combined cards only). */
  summary?: string;
  /** A combined dataset's "…" menu (combined cards only). */
  dataset?: {
    onEditInSheet: () => void;
    onRefresh: () => void;
    onRename?: (name: string) => void;
    onDelete: () => void;
  };
}

const BADGE: Record<string, { label: string; className: string }> = {
  partial: { label: "Partial", className: "bg-orange/12 text-orange" },
  broken: { label: "Broken", className: "bg-red/12 text-red" },
  unavailable: { label: "Unavailable", className: "bg-fill text-secondary" },
};

/** One table on the map: its source, name and rows, then its columns, each a handle to drag onto another card. */
export function SourceCard(props: SourceCardProps) {
  const { card, chip, pos, expanded, lifted, dropping } = props;
  const key = cardKey(card);
  const usable = card.status !== "broken" && card.status !== "unavailable";
  const { setNodeRef: setHandle, listeners } = useDraggable({ id: `card:${key}`, data: { type: "card", key } satisfies DragData, disabled: !usable });
  const { setNodeRef: setTarget, isOver } = useDroppable({ id: `cardDrop:${key}`, data: { type: "card", key } satisfies DragData, disabled: !usable });
  const [renaming, setRenaming] = useState(false);
  // Rename swaps the name for a field; it takes focus once the menu has closed (the menu would take it back).
  const renameField = useRef<HTMLInputElement>(null);
  const renameChosen = useRef(false);

  const shown = expanded ? card.columns : card.columns.slice(0, MAX_COLUMNS);
  const hidden = card.columns.length - MAX_COLUMNS;
  const footer = cardFooter(card);
  const badge = BADGE[card.status];

  const menu: MenuItem[] = props.dataset
    ? [
        { label: "Edit in sheet", icon: <SquarePen {...ICON} />, onSelect: props.dataset.onEditInSheet },
        { label: "Refresh", icon: <RefreshCw {...ICON} />, onSelect: props.dataset.onRefresh, disabled: card.status === "broken" },
        {
          label: "Rename",
          icon: <Pencil {...ICON} />,
          onSelect: () => {
            renameChosen.current = true;
            setRenaming(true);
          },
          disabled: !props.dataset.onRename,
        },
        { label: "Delete", icon: <Trash2 {...ICON} />, onSelect: props.dataset.onDelete, destructive: true },
      ]
    : [];

  return (
    <div
      ref={setTarget}
      role="group"
      aria-label={card.name}
      data-card={key}
      className={`group/card absolute rounded-card bg-surface text-[13px] leading-4 text-label transition-shadow duration-150 ${
        lifted ? "z-20" : "z-10"
      } ${isOver && !lifted ? "outline-2 outline-offset-2 outline-accent" : ""}`}
      style={{ left: pos.x, top: pos.y, width: CARD_W, boxShadow: lifted ? LIFTED_SHADOW : CARD_SHADOW }}
    >
      <div
        ref={setHandle}
        {...listeners}
        className={`flex items-center gap-2 px-3 ${usable ? "cursor-grab active:cursor-grabbing" : ""}`}
        style={{ height: HEADER_H, touchAction: "none" }}
        title={card.problem ?? undefined}
      >
        <SourceChip label={chip.label} tone={chip.tone} />
        {renaming && props.dataset?.onRename ? (
          <RenameField
            ref={renameField}
            name={card.name}
            onDone={(name) => {
              setRenaming(false);
              if (name && name !== card.name) props.dataset?.onRename?.(name);
            }}
          />
        ) : (
          <button
            type="button"
            aria-label={`Open ${card.name}`}
            title={props.summary}
            onClick={props.onOpen}
            className={`min-w-0 flex-1 truncate rounded-[5px] text-left font-semibold hover:underline ${focusRing}`}
          >
            {card.name}
          </button>
        )}
        {badge && (
          <span className={`shrink-0 rounded-[5px] px-1.5 text-[11px] leading-[17px] font-semibold ${badge.className}`}>{badge.label}</span>
        )}
        {card.rows != null && (
          <span className="shrink-0 text-[11.5px] text-tertiary tabular-nums">
            <span>{card.rows.toLocaleString("en-US")}</span>
            <span className="sr-only"> rows</span>
          </span>
        )}
        {props.dataset && (
          <Menu
            items={menu}
            onCloseAutoFocus={(e) => {
              if (!renameChosen.current) return;
              renameChosen.current = false;
              e.preventDefault();
              renameField.current?.focus();
              renameField.current?.select();
            }}
          >
            <button
              type="button"
              aria-label={`Options for ${card.name}`}
              className={`-mr-1.5 inline-flex size-6 shrink-0 items-center justify-center rounded-[6px] text-tertiary hover:bg-fill hover:text-label ${focusRing}`}
            >
              <Ellipsis size={15} strokeWidth={1.75} />
            </button>
          </Menu>
        )}
      </div>

      {shown.length > 0 && (
        <ul aria-label={`Columns of ${card.name}`}>
          {shown.map((c) => (
            <ColumnRow key={c.name} cardKey={key} column={c} draggable={usable} droppable={dropping && usable} />
          ))}
        </ul>
      )}
      {hidden > 0 && (
        <button
          type="button"
          aria-expanded={expanded}
          onClick={props.onToggleExpand}
          className={`block w-full px-3 text-left text-[11.5px] font-medium text-accent hover:underline ${focusRing}`}
          style={{ height: MORE_H }}
        >
          {expanded ? "Show fewer" : `${hidden} more`}
        </button>
      )}
      {footer === "snapshot" && card.snapshot && (
        <p className="flex items-center gap-1 border-t border-separator px-3 text-[11.5px] text-tertiary" style={{ height: FOOTER_H }}>
          <span title={card.snapshot.truncated ? `First ${card.snapshot.rows.toLocaleString("en-US")} rows` : undefined}>
            {`Snapshot ${snapshotLabel(card.snapshot.taken_at)}`}
          </span>
          {props.onRefreshSnapshot && (
            <>
              <span aria-hidden="true">·</span>
              <button
                type="button"
                onClick={props.onRefreshSnapshot}
                disabled={props.refreshing}
                className={`rounded-[4px] font-medium text-accent hover:underline disabled:opacity-50 ${focusRing}`}
              >
                {props.refreshing ? "Refreshing…" : "Refresh"}
              </button>
            </>
          )}
        </p>
      )}
      {footer === "problem" && (
        <p
          className={`truncate border-t border-separator px-3 text-[11.5px] leading-[29px] ${card.status === "broken" ? "text-red" : "text-secondary"}`}
          style={{ height: FOOTER_H }}
          title={card.problem ?? undefined}
        >
          {card.problem ?? "Unavailable"}
        </p>
      )}
      <div style={{ height: BOTTOM_PAD }} />

      {/* The keyboard way to combine: shown on hover or focus, floating just under the card. */}
      {usable && (
        <button
          type="button"
          aria-label={`Combine ${card.name} with…`}
          onClick={props.onCombineWith}
          className={`material absolute -bottom-3 left-1/2 z-10 -translate-x-1/2 rounded-full px-2.5 py-0.5 text-[11.5px] leading-4 font-medium whitespace-nowrap text-accent opacity-0 shadow-[0_0_0_.5px_var(--separator),0_2px_8px_rgba(0,0,0,.08)] transition-opacity duration-150 group-hover/card:opacity-100 focus-visible:opacity-100 [@media(hover:none)]:opacity-100 ${focusRing}`}
        >
          Combine with…
        </button>
      )}
    </div>
  );
}

function ColumnRow({ cardKey: key, column, draggable, droppable }: { cardKey: string; column: MapColumn; draggable: boolean; droppable: boolean }) {
  const data = { type: "column", key, column: column.name } satisfies DragData;
  const { setNodeRef: setHandle, listeners, isDragging } = useDraggable({ id: `col:${key}:${column.name}`, data, disabled: !draggable });
  const { setNodeRef: setTarget, isOver: hot } = useDroppable({ id: `drop:${key}:${column.name}`, data, disabled: !droppable });
  return (
    <li
      ref={(el) => {
        setHandle(el);
        setTarget(el);
      }}
      {...listeners}
      data-column={column.name}
      className={`group/col relative flex items-center gap-2 px-3 transition-colors duration-100 ${draggable ? "cursor-grab" : ""} ${
        hot ? "bg-accent/14 text-label" : column.key_like ? "bg-accent/6 font-medium text-label" : "text-secondary"
      } ${isDragging ? "opacity-50" : ""}`}
      style={{ height: ROW_H, touchAction: "none" }}
    >
      <span className="min-w-0 flex-1 truncate">{column.name}</span>
      <span className="shrink-0 text-[11.5px] font-normal text-tertiary">{column.type}</span>
      {/* The handle: where a line leaves the card, and a hint that the column can be dragged. */}
      {draggable && (
        <span
          aria-hidden="true"
          className="absolute top-1/2 -right-[4px] size-2 -translate-y-1/2 rounded-full bg-surface opacity-0 shadow-[0_0_0_1.5px_var(--accent)] transition-opacity duration-100 group-hover/col:opacity-100"
        />
      )}
    </li>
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
      aria-label="Name"
      data-escape-local
      value={value}
      maxLength={80}
      onChange={(e) => setValue(e.target.value)}
      onPointerDown={(e) => e.stopPropagation()}
      onKeyDown={(e) => {
        e.stopPropagation();
        if (e.key === "Enter") finish(value.trim() || null);
        if (e.key === "Escape") finish(null);
      }}
      onBlur={() => finish(value.trim() || null)}
      className={`h-6 min-w-0 flex-1 rounded-[6px] bg-surface px-1.5 text-[13px] font-semibold text-label shadow-[0_0_0_0.5px_var(--separator)] ${focusRing}`}
    />
  );
}
