import type { Overview } from "../api/types";

type Column = Overview["columns"][number];

/** What to flag about a column, most important first: a column with one value says nothing, a mostly
 *  empty one can't be trusted. */
export function columnFlag(c: Column): { label: string; tone: "warn" | "note" } | null {
  if (c.n_unique <= 1) return { label: "One value", tone: "warn" };
  if (c.missing_pct >= 50) return { label: "Mostly empty", tone: "warn" };
  return null;
}

/** Overall completeness: the share of all cells that have a value. */
export function completeness(columns: Column[]): number | null {
  if (columns.length === 0) return null;
  return 1 - columns.reduce((a, c) => a + c.missing_pct, 0) / 100 / columns.length;
}
