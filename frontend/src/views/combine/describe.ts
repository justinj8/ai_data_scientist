// Plain-language descriptions of recipe parts, shared by the sheet and the data map's popover.
import { ApiError } from "../../api/client";
import type { Agg, ColType, Condition, DatasetOut, Op, PreviewOut, Scalar, Summarize } from "../../api/types";

/** How an operator reads after the column name ("region is West", "order_date is before 2025-01-01"). */
export function opLabel(op: Op, type: ColType): string {
  const date = type === "date";
  switch (op) {
    case "=":
      return "is";
    case "!=":
      return "is not";
    case ">":
      return date ? "is after" : "is over";
    case ">=":
      return date ? "is on or after" : "is at least";
    case "<":
      return date ? "is before" : "is under";
    case "<=":
      return date ? "is on or before" : "is at most";
    case "between":
      return "is between";
    case "in":
      return "is one of";
    case "contains":
      return "contains";
    case "is_empty":
      return "is empty";
    case "not_empty":
      return "is not empty";
  }
}

export const show = (v: Scalar | undefined) => (v === null || v === undefined ? "" : String(v));

/** A condition as a short phrase: "region is West", "order_date in 2024", "units is between 1 and 5". */
export function describeCondition(c: Condition, type: ColType): string {
  const v = c.value;
  if (c.op === "is_empty" || c.op === "not_empty") return `${c.column} ${opLabel(c.op, type)}`;
  if (c.op === "between" && Array.isArray(v)) {
    const [a, b] = v.map(show);
    const year = /^(\d{4})-01-01$/.exec(a)?.[1];
    if (type === "date" && year && b === `${year}-12-31`) return `${c.column} in ${year}`;
    return `${c.column} is between ${a} and ${b}`;
  }
  if (Array.isArray(v)) return `${c.column} is one of ${v.map(show).join(", ")}`;
  return `${c.column} ${opLabel(c.op, type)} ${show(v)}`;
}

const VERB: Record<Agg, string> = { sum: "summed", mean: "averaged", count: "counted", min: "summarized", max: "summarized" };

function list(items: string[]): string {
  if (items.length <= 1) return items.join("");
  return `${items.slice(0, -1).join(", ")} and ${items[items.length - 1]}`;
}

/** "orders summed per month and region": the verb from the measures, then the groups with time first. */
export function describeSummary(table: string, s: Pick<Summarize, "by" | "measures">): string {
  const aggs = [...new Set(s.measures.map((m) => m.agg))];
  const verb = aggs.length === 0 ? "grouped" : aggs.length === 1 ? VERB[aggs[0]] : "summarized";
  const groups = [...s.by.filter((k) => k.bucket), ...s.by.filter((k) => !k.bucket)].map((k) => k.bucket ?? k.column);
  return groups.length ? `${table} ${verb} per ${list(groups)}` : `${table} ${verb}`;
}

/**
 * Dataset names as a list that reads one way only: '"orders + targets" and "revenue vs target"'. Names often hold
 * " + " (the default "orders + targets") or "and", so each is quoted.
 */
export function quotedList(names: string[]): string {
  return list(names.map((n) => `"${n}"`));
}

/** What Delete removes, and which datasets built on this one it leaves Broken (the sidebar's and the map's confirm). */
export function deleteDescription(ds: Pick<DatasetOut, "id">, all: readonly DatasetOut[]): string {
  const readers = all.filter((d) => d.recipe.inputs.some((i) => "dataset" in i.ref && i.ref.dataset === ds.id)).map((d) => d.name);
  const base = "Its recipe and snapshots are removed. The tables it reads stay as they are.";
  return readers.length ? `${base} ${quotedList(readers)} ${readers.length === 1 ? "reads" : "read"} it and will show as Broken.` : base;
}

/** A combined row's cell, the same in the sheet's preview and the map's strip: numbers to two decimals. */
export function previewCell(v: unknown): string {
  if (v === null || v === undefined) return "";
  if (typeof v === "number") return Number.isInteger(v) ? v.toLocaleString("en-US") : v.toLocaleString("en-US", { maximumFractionDigits: 2 });
  if (typeof v === "object") return JSON.stringify(v);
  return String(v);
}

export const EXPLOSION_ROWS = 2_000_000;
const GUARD_PREFIX = "This would create about";

/** The explosion guard's message when it applies: from the warnings, or written here from the estimate. */
export function explosionWarning(estimatedRows: number, warnings: string[]): string | null {
  const own = warnings.find((w) => w.startsWith(GUARD_PREFIX));
  if (own) return own;
  if (estimatedRows > EXPLOSION_ROWS) {
    return `${GUARD_PREFIX} ${estimatedRows.toLocaleString("en-US")} rows because keys repeat on both sides. Summarize one side first.`;
  }
  return null;
}


/** When a snapshot was taken, the way the map and inspector badge it: "2:14 pm" today, "Nov 30, 2:14 pm" before. */
export function snapshotLabel(iso: string, now: Date = new Date()): string {
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return "";
  const time = d.toLocaleTimeString("en-US", { hour: "numeric", minute: "2-digit" }).replace(/\s?([AP])M$/, (_, x: string) => ` ${x.toLowerCase()}m`);
  if (d.toDateString() === now.toDateString()) return time;
  return `${d.toLocaleDateString("en-US", { month: "short", day: "numeric" })}, ${time}`;
}

/**
 * A refresh keeps the old snapshot when a pull fails and notes the error on it (until a refresh succeeds):
 * "Couldn't refresh: <error>. Showing the snapshot from 2:14 pm." for the first such snapshot, or null.
 */
export function refreshFailure(datasets: readonly DatasetOut[]): string | null {
  for (const d of datasets) {
    const s = d.snapshots.find((x) => x.error);
    if (s) return `Couldn't refresh: ${s.error!.replace(/\.$/, "")}. Showing the snapshot from ${snapshotLabel(s.taken_at)}.`;
  }
  return null;
}

export type ColumnChangeInfo = { removed: string[]; added: string[]; breaks: string[] };

/** The change from the preview, or from a save the server refused because it breaks datasets that read this one. */
export function columnChange(preview: PreviewOut | undefined, saveError: unknown): ColumnChangeInfo {
  const refused = saveError && saveError instanceof ApiError && saveError.status === 409 ? saveError.breaks : undefined;
  return {
    removed: preview?.removed_columns ?? (refused ? (saveError as ApiError).removedColumns ?? [] : []),
    added: preview?.added_columns ?? [],
    breaks: refused?.length ? refused : (preview?.breaks ?? []),
  };
}
