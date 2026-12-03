import type { DashAgg, DashboardQuery, DashFilter, DashGrain } from "../../api/types";

/** The dashboard's own state: which table, how to measure it, and the active filters. */
export type DashState = {
  source?: string;
  table?: string;
  filters: DashFilter[];
  date_from: string | null;
  date_to: string | null;
  measure: string | null;
  agg: DashAgg | null;
  grain: DashGrain | null;
  split: string | null;
};

export const EMPTY_STATE: DashState = {
  filters: [],
  date_from: null,
  date_to: null,
  measure: null,
  agg: null,
  grain: null,
  split: null,
};

/** A new table starts from the automatic dashboard: no filters, the table's own measure. */
export function forTable(source: string, table: string): DashState {
  return { ...EMPTY_STATE, source, table };
}

/** Add the value to its column's filter, or take it out (dropping the filter when it empties). */
export function toggleValue(s: DashState, column: string, value: string): DashState {
  const current = s.filters.find((f) => f.column === column);
  if (!current) return { ...s, filters: [...s.filters, { column, values: [value] }] };
  const has = current.values.map(String).includes(value);
  const values = has ? current.values.filter((v) => String(v) !== value) : [...current.values, value];
  return {
    ...s,
    filters: values.length
      ? s.filters.map((f) => (f.column === column ? { column, values } : f))
      : s.filters.filter((f) => f.column !== column),
  };
}

export function removeFilter(s: DashState, column: string): DashState {
  return { ...s, filters: s.filters.filter((f) => f.column !== column) };
}

/** A drag-selection on the trend (Plotly gives "2024-03-04 12:00:00.123") as an inclusive day range. */
export function setRange(s: DashState, range: [string, string] | null): DashState {
  if (!range) return { ...s, date_from: null, date_to: null };
  const [a, b] = range.map((x) => x.slice(0, 10)).sort();
  return { ...s, date_from: a, date_to: b };
}

export function clearFilters(s: DashState): DashState {
  return { ...s, filters: [], date_from: null, date_to: null };
}

export function filterCount(s: DashState): number {
  return s.filters.length + (s.date_from || s.date_to ? 1 : 0);
}

/** The request body: only what is set, so an empty state asks for the automatic dashboard. */
export function toQuery(s: DashState): DashboardQuery {
  const q: DashboardQuery = {};
  if (s.source && s.table) {
    q.source = s.source;
    q.table = s.table;
  }
  if (s.filters.length) q.filters = s.filters;
  if (s.date_from) q.date_from = s.date_from;
  if (s.date_to) q.date_to = s.date_to;
  if (s.measure) q.measure = s.measure;
  if (s.agg) q.agg = s.agg;
  if (s.grain) q.grain = s.grain;
  if (s.split) q.split = s.split;
  return q;
}
