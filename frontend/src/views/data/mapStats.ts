import type { ColType, MapCard, MapLink } from "../../api/types";

export type Summary = {
  tables: number;
  rows: number;
  /** Tables whose row count isn't known (an unreachable database). */
  unknownRows: number;
  columns: number;
  types: Record<ColType, number>;
  keys: number;
  links: number;
  largest: { name: string; share: number } | null;
};

/** What's on the map, in numbers: tables, rows, columns by type, key-like columns and links. Broken and
 *  unavailable tables count as tables but add no rows. */
export function mapSummary(cards: MapCard[], links: MapLink[]): Summary {
  const types: Record<ColType, number> = { number: 0, text: 0, date: 0, bool: 0 };
  let rows = 0;
  let unknownRows = 0;
  let columns = 0;
  let keys = 0;
  let largest: MapCard | null = null;
  for (const c of cards) {
    if (c.rows == null) unknownRows++;
    else {
      rows += c.rows;
      if (!largest || c.rows > (largest.rows ?? 0)) largest = c;
    }
    for (const col of c.columns) {
      columns++;
      types[col.type]++;
      if (col.key_like) keys++;
    }
  }
  return {
    tables: cards.length,
    rows,
    unknownRows,
    columns,
    types,
    keys,
    links: new Set(links.map((l) => l.dataset_id)).size,
    largest: largest && rows > 0 && cards.length > 1 ? { name: largest.name, share: (largest.rows ?? 0) / rows } : null,
  };
}
