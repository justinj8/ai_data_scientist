import type { Insight } from "../../api/types";

const NAMES: Record<string, [string, string]> = {
  chart: ["chart", "charts"],
  table: ["table", "tables"],
  metrics: ["set of figures", "sets of figures"],
  text: ["note", "notes"],
  image: ["image", "images"],
  error: ["error", "errors"],
};

/** What the board holds, in words: "3 charts, 2 tables and 1 set of figures, 2 with notes". */
export function boardSummary(items: Insight[]): string {
  const counts = new Map<string, number>();
  for (const it of items) counts.set(it.block.type, (counts.get(it.block.type) ?? 0) + 1);
  const parts = [...counts.entries()]
    .sort((a, b) => b[1] - a[1])
    .map(([type, n]) => `${n} ${(NAMES[type] ?? [type, `${type}s`])[n === 1 ? 0 : 1]}`);
  const list = parts.length > 1 ? `${parts.slice(0, -1).join(", ")} and ${parts[parts.length - 1]}` : (parts[0] ?? "");
  const noted = items.filter((i) => i.note?.trim()).length;
  return noted > 0 ? `${list}, ${noted} with notes` : list;
}

/** How long the board has been gathering: the oldest and newest pins. */
export function boardSpan(items: Insight[]): { first: Date; last: Date } | null {
  const ts = items.map((i) => Date.parse(i.created_at)).filter(Number.isFinite);
  if (ts.length === 0) return null;
  return { first: new Date(Math.min(...ts)), last: new Date(Math.max(...ts)) };
}
