import { observeElementRect, useVirtualizer, type Virtualizer } from "@tanstack/react-virtual";
import { useMemo, useRef } from "react";
import type { TableBlock } from "../api/types";

const ROW_HEIGHT = 32;
const HEADER_HEIGHT = 32;
const OVERSCAN = 8;
// Column widths come from the widest values in the first rows, so they stay put while rows scroll in and out.
const WIDTH_SAMPLE = 500;
const CHAR_PX = 7.4;
const CELL_PAD_PX = 24;
const MIN_COL_PX = 64;
const MAX_COL_PX = 320;

function fmt(v: unknown): string {
  if (v === null || v === undefined) return "";
  if (typeof v === "number") {
    if (Number.isInteger(v)) return v.toLocaleString();
    return Math.abs(v) >= 1000 ? v.toLocaleString(undefined, { maximumFractionDigits: 2 }) : String(+v.toPrecision(6));
  }
  if (typeof v === "object") return JSON.stringify(v);
  return String(v);
}

export type DataTableProps = (
  | { columns: string[]; rows: unknown[][]; height?: number; label?: string; block?: never; maxHeight?: never }
  /** Block form, used by answer and Board cards: `maxHeight` caps the height and a note shows truncated totals. */
  | { block: TableBlock; maxHeight?: number; label?: string; columns?: never; rows?: never; height?: never }
) & {
  /** How a cell reads; the default keeps six significant digits. */
  format?: (v: unknown) => string;
};

/**
 * A table of query results whose rows are virtualized (32 px each) under a sticky header, so a few
 * thousand rows scroll as smoothly as ten. The table is never taller than `height`; short tables shrink.
 */
export function DataTable(props: DataTableProps) {
  const columns = props.block ? props.block.columns : props.columns;
  const rows = props.block ? props.block.rows : props.rows;
  const height = (props.block ? props.maxHeight : props.height) ?? 320;
  const totalRows = props.block?.total_rows;
  const format = props.format ?? fmt;

  const scrollRef = useRef<HTMLDivElement>(null);
  const virtualizer = useVirtualizer({
    count: rows.length,
    getScrollElement: () => scrollRef.current,
    estimateSize: () => ROW_HEIGHT,
    overscan: OVERSCAN,
    // A container without layout yet (hidden, or a test DOM) reports 0 px; render the first screenful anyway.
    observeElementRect: (instance: Virtualizer<HTMLDivElement, Element>, cb) =>
      observeElementRect(instance, (rect) => cb(rect.height > 0 ? rect : { width: rect.width, height })),
  });

  const { numeric, widths } = useMemo(() => {
    const sample = rows.slice(0, WIDTH_SAMPLE);
    return {
      numeric: columns.map((_, i) => sample.some((r) => typeof r[i] === "number")),
      widths: columns.map((c, i) => {
        const chars = sample.reduce((m, r) => Math.max(m, format(r[i]).length), c.length);
        return Math.min(MAX_COL_PX, Math.max(MIN_COL_PX, Math.ceil(chars * CHAR_PX + CELL_PAD_PX)));
      }),
    };
  }, [columns, rows, format]);
  const tableWidth = widths.reduce((a, b) => a + b, 0);

  const items = virtualizer.getVirtualItems();
  const before = items.length ? items[0].start : 0;
  const after = items.length ? virtualizer.getTotalSize() - items[items.length - 1].end : 0;
  const align = (i: number) => (numeric[i] ? "text-right" : "text-left");

  return (
    <div>
      <div
        ref={scrollRef}
        // Focusable so the rows can be scrolled from the keyboard.
        tabIndex={0}
        className="overflow-auto rounded-control bg-surface hairline outline-none focus-visible:shadow-[0_0_0_3px_color-mix(in_srgb,var(--accent)_30%,transparent)]"
        style={{ maxHeight: height }}
      >
        <table
          aria-label={props.label}
          aria-rowcount={rows.length + 1}
          className="tabular w-full table-fixed border-separate border-spacing-0 text-[13px] leading-4"
          style={{ minWidth: tableWidth }}
        >
          <colgroup>
            {widths.map((w, i) => (
              <col key={i} style={{ width: w }} />
            ))}
          </colgroup>
          <thead className="sticky top-0 z-10">
            <tr aria-rowindex={1} style={{ height: HEADER_HEIGHT }}>
              {columns.map((c, i) => (
                <th
                  key={c + i}
                  scope="col"
                  title={c}
                  className={`material truncate border-b-[0.5px] border-separator px-3 font-medium text-secondary ${align(i)}`}
                >
                  {c}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {before > 0 && (
              <tr aria-hidden="true" style={{ height: before }}>
                <td colSpan={columns.length} className="p-0" />
              </tr>
            )}
            {items.map((item) => {
              const row = rows[item.index];
              return (
                <tr key={item.key} aria-rowindex={item.index + 2} style={{ height: ROW_HEIGHT }} className={item.index % 2 ? "bg-fill/50" : undefined}>
                  {columns.map((_, i) => {
                    const text = format(row[i]);
                    return (
                      <td key={i} title={text.length > 24 ? text : undefined} className={`truncate px-3 text-label ${align(i)}`}>
                        {text}
                      </td>
                    );
                  })}
                </tr>
              );
            })}
            {after > 0 && (
              <tr aria-hidden="true" style={{ height: after }}>
                <td colSpan={columns.length} className="p-0" />
              </tr>
            )}
          </tbody>
        </table>
      </div>
      {totalRows !== undefined && totalRows > rows.length && (
        <p className="t-caption mt-1 text-tertiary">
          Showing {rows.length.toLocaleString()} of {totalRows.toLocaleString()} rows
        </p>
      )}
    </div>
  );
}
