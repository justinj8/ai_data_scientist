// What the combine UI can pick from: every table of every source plus the saved combined datasets, with their
// columns typed the way recipes see them. Shared by the guided sheet and the data map's popover.
import { useQueries, useQuery } from "@tanstack/react-query";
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

/** A database or DuckDB type name as one of the recipe's four column types. */
export function colType(dtype: string): ColType {
  const t = dtype.toLowerCase();
  if (/bool/.test(t)) return "bool";
  if (/date|time/.test(t)) return "date";
  if (/int|float|double|decimal|numeric|real|number|money|hugeint/.test(t)) return "number";
  return "text";
}

// Sources report sqlglot dialects ("postgres", "tsql"); connection engines ("postgresql", "mssql") read the same.
const DIALECT: Record<string, string> = {
  postgres: "Postgres",
  postgresql: "Postgres",
  tsql: "SQL Server",
  mysql: "MySQL",
  sqlite: "SQLite",
  mssql: "SQL Server",
  snowflake: "Snowflake",
  bigquery: "BigQuery",
  duckdb: "DuckDB",
};

/** A database dialect as people know it ("postgresql" is "Postgres"); a known display name stays as it is. */
export function dialectLabel(dialect: string | null | undefined): string {
  const d = dialect ?? "";
  return DIALECT[d.toLowerCase()] ?? (Object.values(DIALECT).includes(d) ? d : "Database");
}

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
        chip: s.kind === "file" ? fileChip(t) : dialectLabel(s.dialect),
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
    const slug = d.slug;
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

/**
 * The workspace's schema and datasets as pickable tables (shared query keys, so saves refresh them).
 * ``typed`` are the tables in use: their columns are typed by the server's recipe catalog (the types filters,
 * buckets and suggestions run on, e.g. ISO dates kept as SQLite TEXT read as dates), the schema dtype until it answers.
 */
export function useCatalog(wid: string, exclude?: string, typed: Ref[] = []) {
  const schema = useQuery({ queryKey: ["schema", wid], queryFn: () => api.getSchema(wid) });
  const datasets = useQuery({ queryKey: ["datasets", wid], queryFn: () => api.listDatasets(wid) });
  const options = useMemo(
    () => buildOptions(schema.data?.sources ?? [], datasets.data?.datasets ?? [], exclude),
    [schema.data, datasets.data, exclude],
  );
  // Keyed on when the schema and datasets last changed, so a refresh or a save re-reads the types.
  const version = `${schema.dataUpdatedAt}:${datasets.dataUpdatedAt}`;
  const chosen = [...new Map(typed.filter(refChosen).map((r) => [refKey(r), r])).values()];
  const types = useQueries({
    queries: chosen.map((ref) => ({
      queryKey: ["columnTypes", wid, refKey(ref), version],
      queryFn: () => api.columnTypes(wid, ref),
      retry: false,
      staleTime: Infinity,
    })),
    combine: (results) => results.map((r) => r.data),
  });
  // Stable while nothing changes, so the options handed out keep their identity between renders.
  const typedKey = JSON.stringify([chosen.map((r) => refKey(r)), types]);
  const byKey = useMemo(() => {
    const out = new Map<string, TableOption>();
    chosen.forEach((ref, i) => {
      const cols = types[i]?.columns;
      const o = options.find((x) => x.key === refKey(ref));
      if (o && cols) out.set(o.key, { ...o, columns: cols.map((c) => ({ name: c.name, type: c.type })) });
    });
    return out;
    // eslint-disable-next-line react-hooks/exhaustive-deps -- chosen and types are rebuilt each render; typedKey names them
  }, [options, typedKey]);
  return {
    options,
    datasets: datasets.data?.datasets,
    loading: schema.isLoading || datasets.isLoading,
    error: schema.error ?? datasets.error,
    find: (ref: Ref) => byKey.get(refKey(ref)) ?? options.find((o) => o.key === refKey(ref)),
  };
}
