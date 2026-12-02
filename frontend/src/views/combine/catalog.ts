// What the combine UI can pick from: every table of every source plus the saved combined datasets, with their
// columns typed the way recipes see them. Shared by the guided sheet and the data map's popover.
import { useQuery } from "@tanstack/react-query";
import { useMemo } from "react";
import { api } from "../../api/client";
import type { ColType, DatasetOut, RecipeInput, Ref, SourceOut, TableInfo } from "../../api/types";

export type ColumnMeta = { name: string; type: ColType };

/** A pickable table: a source table, or a combined dataset (referenced by id). */
export type TableOption = {
  key: string;
  ref: Ref;
  label: string;
  /** "Excel", "CSV", "Postgres", "Combined"… */
  chip: string;
  tone: ChipTone;
  /** The group it is listed under: the source name, or "Combined". */
  group: string;
  rows: number | null;
  columns: ColumnMeta[];
  /** Where the inspector finds it ("combined" + slug for datasets). */
  inspect: { source: string; table: string };
};
export type ChipTone = "file" | "database" | "combined";

export const COMBINED_SOURCE = "combined";

export const refKey = (ref: Ref): string => ("dataset" in ref ? `dataset:${ref.dataset}` : `table:${ref.source}/${ref.table}`);
export const refChosen = (ref: Ref): boolean => ("dataset" in ref ? !!ref.dataset : !!ref.source && !!ref.table);

const RESERVED = new Set(
  (
    "all analyse analyze and any array as asc between both by case cast check collate column constraint create " +
    "current_date current_time current_user default delete desc distinct do drop else end except false fetch for " +
    "foreign from grant group having in insert intersect into is join lateral leading like limit not null offset on " +
    "only or order primary references returning select some table then to trailing true union unique update user " +
    "using values when where window with"
  ).split(" "),
);

/** The backend's ``normalize_identifier``: how a dataset's name becomes its view (``combined.<slug>``). */
export function datasetSlug(name: string): string {
  let text = name
    .normalize("NFKD")
    .replace(/[\u0080-\uffff]/g, "")
    .trim()
    .replace(/([a-z0-9])([A-Z])/g, "$1_$2");
  text = text.replace(/[^0-9a-zA-Z]+/g, "_").replace(/^_+|_+$/g, "").toLowerCase().replace(/_+/g, "_");
  if (!text) return "col";
  if (/^\d/.test(text)) text = `_${text}`;
  return RESERVED.has(text) ? `${text}_` : text;
}

/** A database or DuckDB type name as one of the recipe's four column types. */
export function colType(dtype: string): ColType {
  const t = dtype.toLowerCase();
  if (/bool/.test(t)) return "bool";
  if (/date|time/.test(t)) return "date";
  if (/int|float|double|decimal|numeric|real|number|money|hugeint/.test(t)) return "number";
  return "text";
}

const DIALECT: Record<string, string> = {
  postgresql: "Postgres",
  mysql: "MySQL",
  sqlite: "SQLite",
  mssql: "SQL Server",
  snowflake: "Snowflake",
  bigquery: "BigQuery",
  duckdb: "DuckDB",
};

function fileChip(t: TableInfo): string {
  const original = (t.original_name ?? "").toLowerCase();
  if (/\.xlsx\b/.test(original)) return "Excel";
  if (/\.csv\b/.test(original)) return "CSV";
  return "File";
}

const columnsOf = (t: TableInfo | undefined): ColumnMeta[] => (t?.columns ?? []).map((c) => ({ name: c.name, type: colType(c.dtype) }));

/** Build the pickable tables from the schema and the dataset list. ``exclude`` drops a dataset (the one being edited). */
export function buildOptions(sources: SourceOut[], datasets: DatasetOut[], exclude?: string): TableOption[] {
  const out: TableOption[] = [];
  for (const s of sources) {
    if (s.kind === "combined" || s.status === "unavailable") continue;
    for (const t of s.tables) {
      const ref = { source: s.name, table: t.name };
      out.push({
        key: refKey(ref),
        ref,
        label: t.name,
        chip: s.kind === "file" ? fileChip(t) : (DIALECT[s.dialect ?? ""] ?? "Database"),
        tone: s.kind === "file" ? "file" : "database",
        group: s.name,
        rows: t.row_count ?? null,
        columns: columnsOf(t),
        inspect: ref,
      });
    }
  }
  const views = sources.find((s) => s.kind === "combined")?.tables ?? [];
  for (const d of datasets) {
    if (d.id === exclude) continue;
    const slug = datasetSlug(d.name);
    const ref = { dataset: d.id };
    out.push({
      key: refKey(ref),
      ref,
      label: d.name,
      chip: "Combined",
      tone: "combined",
      group: "Combined",
      rows: d.rows,
      columns: columnsOf(views.find((v) => v.name === slug)),
      inspect: { source: COMBINED_SOURCE, table: slug },
    });
  }
  return out;
}

/** The columns an input hands to the join: its own, or after a summary its groups and measures. */
export function outputColumns(input: RecipeInput, raw: ColumnMeta[]): ColumnMeta[] {
  const s = input.summarize;
  if (!s) return raw;
  const typeOf = (c: string) => raw.find((r) => r.name === c)?.type ?? "text";
  return [
    ...s.by.map((k) => (k.bucket ? { name: `${k.column}_${k.bucket}`, type: "text" as const } : { name: k.column, type: typeOf(k.column) })),
    ...s.measures.map((m) => ({
      name: m.agg === "sum" ? m.column : m.agg === "count" ? "row_count" : `${m.column}_${m.agg}`,
      type: "number" as const,
    })),
  ];
}

/** The workspace's schema and datasets as pickable tables (shared query keys, so saves refresh them). */
export function useCatalog(wid: string, exclude?: string) {
  const schema = useQuery({ queryKey: ["schema", wid], queryFn: () => api.getSchema(wid) });
  const datasets = useQuery({ queryKey: ["datasets", wid], queryFn: () => api.listDatasets(wid) });
  const options = useMemo(
    () => buildOptions(schema.data?.sources ?? [], datasets.data?.datasets ?? [], exclude),
    [schema.data, datasets.data, exclude],
  );
  return {
    options,
    datasets: datasets.data?.datasets,
    loading: schema.isLoading || datasets.isLoading,
    error: schema.error ?? datasets.error,
    find: (ref: Ref) => options.find((o) => o.key === refKey(ref)),
  };
}
