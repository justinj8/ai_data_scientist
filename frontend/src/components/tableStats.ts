/** Column statistics for DataTable's summary row. */

export type ColumnStats = { count: number; sum: number; mean: number; min: number; max: number; median: number };

/** Statistics over a column's numbers; blanks and text are skipped. Null when it holds no numbers. */
export function columnStats(rows: unknown[][], col: number): ColumnStats | null {
  const xs = rows.map((r) => r[col]).filter((v): v is number => typeof v === "number" && Number.isFinite(v));
  if (xs.length === 0) return null;
  const sorted = [...xs].sort((a, b) => a - b);
  const sum = xs.reduce((a, b) => a + b, 0);
  const mid = sorted.length >> 1;
  return {
    count: xs.length,
    sum,
    mean: sum / xs.length,
    min: sorted[0],
    max: sorted[sorted.length - 1],
    median: sorted.length % 2 ? sorted[mid] : (sorted[mid - 1] + sorted[mid]) / 2,
  };
}

/** A column of IDs (named like one, or whole numbers each different) gets no summary: their average means nothing. */
export function looksLikeId(name: string, rows: unknown[][], col: number): boolean {
  if (/(^|_)(id|key|code|zip|year)$/i.test(name) || /Id$/.test(name)) return true;
  const xs = rows.map((r) => r[col]).filter((v): v is number => typeof v === "number");
  return xs.length > 10 && xs.every(Number.isInteger) && new Set(xs).size === xs.length;
}
