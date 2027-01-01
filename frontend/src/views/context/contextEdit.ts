import type { ColumnNote, ContextEdit, MetricDef, WorkspaceContext } from "../../api/types";

export const EMPTY_EDIT: ContextEdit = { about: "", rules: [], metrics: [], columns: [] };

/** The editable part of a stored context. */
export function editOf(ctx: WorkspaceContext | undefined): ContextEdit {
  if (!ctx) return EMPTY_EDIT;
  return { about: ctx.about, rules: ctx.rules, metrics: ctx.metrics, columns: ctx.columns };
}

/** A metric is saved once it has both a name and a definition. */
export const isComplete = (m: MetricDef) => m.name.trim() !== "" && m.definition.trim() !== "";

/** The first metric name used twice (case-insensitive), which the server refuses. */
export function duplicateName(metrics: MetricDef[]): string | null {
  const seen = new Set<string>();
  for (const m of metrics.filter(isComplete)) {
    const key = m.name.trim().toLowerCase();
    if (seen.has(key)) return m.name.trim();
    seen.add(key);
  }
  return null;
}

/** What gets sent: blank rules, blank notes and unfinished metrics are left out. */
export function toSave(edit: ContextEdit): ContextEdit {
  return {
    about: edit.about.trim(),
    rules: edit.rules.map((r) => r.trim()).filter(Boolean),
    metrics: edit.metrics.filter(isComplete).map((m) => ({
      ...m,
      name: m.name.trim(),
      definition: m.definition.trim(),
      sql: m.sql?.trim() || null,
      unit: m.unit?.trim() || null,
      source: m.source || null,
    })),
    columns: edit.columns.filter((c) => c.description.trim() !== "").map((c) => ({ ...c, description: c.description.trim() })),
  };
}

export const sameEdit = (a: ContextEdit, b: ContextEdit) => JSON.stringify(toSave(a)) === JSON.stringify(toSave(b));

/** The note for one column, or "". */
export function noteFor(columns: ColumnNote[], source: string, table: string, column: string): string {
  return columns.find((c) => c.source === source && c.table === table && c.column === column)?.description ?? "";
}

/** Set (or clear, with "") one column's note. */
export function setNote(columns: ColumnNote[], source: string, table: string, column: string, description: string): ColumnNote[] {
  const rest = columns.filter((c) => !(c.source === source && c.table === table && c.column === column));
  return description === "" ? rest : [...rest, { source, table, column, description }];
}

/** Fill the columns that have no note yet with drafted text; notes the user wrote are kept. Returns the new notes
 *  and how many were filled. */
export function applyDraft(
  columns: ColumnNote[],
  source: string,
  table: string,
  drafts: Record<string, string>,
): { columns: ColumnNote[]; filled: number } {
  let next = columns;
  let filled = 0;
  for (const [column, text] of Object.entries(drafts)) {
    if (noteFor(next, source, table, column).trim() !== "") continue;
    next = setNote(next, source, table, column, text);
    filled += 1;
  }
  return { columns: next, filled };
}

/** How many columns of a table have a note. */
export function describedCount(columns: ColumnNote[], source: string, table: string): number {
  return columns.filter((c) => c.source === source && c.table === table && c.description.trim() !== "").length;
}
