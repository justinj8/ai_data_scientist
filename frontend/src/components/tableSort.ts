/** Sorting for DataTable: which row goes where when a header is clicked. */

export type Sort = { col: number; desc: boolean } | null;
const collator = new Intl.Collator(undefined, { numeric: true, sensitivity: "base" });

/** Row order for a sort: numbers by value, everything else as text (so "item 9" comes before "item 10"),
 *  blanks last whichever way it runs. Stable, so equal values keep their original order. */
export function sortOrder(rows: unknown[][], sort: Sort): number[] {
  const order = rows.map((_, i) => i);
  if (!sort) return order;
  const { col, desc } = sort;
  const blank = (v: unknown) => v === null || v === undefined || v === "";
  return order.sort((a, b) => {
    const x = rows[a][col];
    const y = rows[b][col];
    if (blank(x) || blank(y)) return blank(x) === blank(y) ? a - b : blank(x) ? 1 : -1;
    const c = typeof x === "number" && typeof y === "number" ? x - y : collator.compare(String(x), String(y));
    return (desc ? -c : c) || a - b;
  });
}
