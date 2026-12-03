// Geometry of the data map: card sizes, where cards go at first, and where a line meets a card.
import type { MapCard, MapEndpoint, MapLink } from "../../api/types";

export type Point = { x: number; y: number };
export type Positions = Record<string, Point>;

export const CARD_W = 220;
/** Columns shown before "N more". */
export const MAX_COLUMNS = 12;
// Fixed row heights, so lines can find a column without measuring the DOM.
export const HEADER_H = 44;
export const ROW_H = 24;
export const MORE_H = 26;
export const FOOTER_H = 30;
export const BOTTOM_PAD = 6;

const PAD = 32; // canvas edge
const COL_GAP = 104; // room for the curves between columns of cards
const ROW_GAP = 24;

/** Stable id of a card: its source and table ("shop.orders", "combined.orders_targets"). */
export const cardKey = (c: Pick<MapCard, "source" | "table">): string => `${c.source}.${c.table}`;
export const endpointKey = (e: MapEndpoint): string => `${e.source}.${e.table}`;

/** The note under the columns: a database snapshot, or why the card can't be used. */
export function cardFooter(c: MapCard): "snapshot" | "problem" | null {
  if (c.status === "unavailable" || (c.status === "broken" && c.problem)) return "problem";
  if (c.kind === "database" && c.snapshot) return "snapshot";
  return null;
}

export const shownColumns = (c: MapCard, expanded = false): number =>
  expanded ? c.columns.length : Math.min(c.columns.length, MAX_COLUMNS);

export function cardHeight(c: MapCard, expanded = false): number {
  const more = c.columns.length > MAX_COLUMNS ? MORE_H : 0;
  return HEADER_H + shownColumns(c, expanded) * ROW_H + more + (cardFooter(c) ? FOOTER_H : 0) + BOTTOM_PAD;
}

/** The y (within the card) where a column's line attaches: its row, or "N more" when it is folded away. */
export function columnAnchorY(c: MapCard, column: string | null | undefined, expanded = false): number {
  const i = column ? c.columns.findIndex((col) => col.name === column) : -1;
  if (i < 0) return HEADER_H / 2;
  if (i >= shownColumns(c, expanded)) return HEADER_H + shownColumns(c, expanded) * ROW_H + MORE_H / 2;
  return HEADER_H + i * ROW_H + ROW_H / 2;
}

type Box = { x: number; y: number; h: number };
const clash = (a: Box, b: Box) => a.x < b.x + CARD_W && b.x < a.x + CARD_W && a.y < b.y + b.h && b.y < a.y + a.h;

/**
 * Where each card goes at first: one column per source, left to right in the order sources appear, then the
 * combined datasets in a final column ordered by their first input. Saved positions win; a card placed here
 * steps down past any saved card in its way, so nothing overlaps.
 */
export function autoLayout(
  cards: MapCard[],
  links: MapLink[],
  saved: Positions = {},
  expanded: ReadonlySet<string> = new Set(),
): Positions {
  const columns: MapCard[][] = [];
  const bySource = new Map<string, MapCard[]>();
  const combined: MapCard[] = [];
  for (const c of cards) {
    if (c.kind === "combined") {
      combined.push(c);
      continue;
    }
    let col = bySource.get(c.source);
    if (!col) {
      col = [];
      bySource.set(c.source, col);
      columns.push(col);
    }
    col.push(c);
  }

  // Combined cards follow their first input; a dataset built on another follows that one.
  const order = new Map<string, number>();
  cards.filter((c) => c.kind !== "combined").forEach((c, i) => order.set(cardKey(c), i));
  const firstInput = new Map<string, string>();
  for (const l of links) {
    if (l.kind !== "input") continue;
    const to = endpointKey(l.to);
    if (!firstInput.has(to)) firstInput.set(to, endpointKey(l.from));
  }
  const rank = (key: string, seen = new Set<string>()): number => {
    if (order.has(key)) return order.get(key)!;
    const from = firstInput.get(key);
    if (!from || seen.has(key)) return Number.MAX_SAFE_INTEGER;
    seen.add(key);
    return rank(from, seen) + 0.5;
  };
  const ranks = new Map(combined.map((c, i) => [cardKey(c), [rank(cardKey(c)), i] as const]));
  combined.sort((a, b) => {
    const [ra, ia] = ranks.get(cardKey(a))!;
    const [rb, ib] = ranks.get(cardKey(b))!;
    return ra - rb || ia - ib;
  });
  if (combined.length) columns.push(combined);

  const height = (c: MapCard) => cardHeight(c, expanded.has(cardKey(c)));
  const fixed: Box[] = cards.filter((c) => saved[cardKey(c)]).map((c) => ({ ...saved[cardKey(c)], h: height(c) }));
  const out: Positions = {};
  columns.forEach((col, i) => {
    const x = PAD + i * (CARD_W + COL_GAP);
    let y = PAD;
    for (const c of col) {
      const key = cardKey(c);
      if (saved[key]) {
        out[key] = { ...saved[key] };
        continue;
      }
      const h = height(c);
      for (let hit = fixed.find((f) => clash(f, { x, y, h })); hit; hit = fixed.find((f) => clash(f, { x, y, h }))) {
        y = hit.y + hit.h + ROW_GAP;
      }
      out[key] = { x, y };
      y += h + ROW_GAP;
    }
  });
  return out;
}

/** The canvas size that holds every card, with room to drop beside them and to scroll above the preview strip. */
export function canvasSize(cards: MapCard[], pos: Positions, expanded: ReadonlySet<string>): { width: number; height: number } {
  let width = 0;
  let height = 0;
  for (const c of cards) {
    const p = pos[cardKey(c)];
    if (!p) continue;
    width = Math.max(width, p.x + CARD_W);
    height = Math.max(height, p.y + cardHeight(c, expanded.has(cardKey(c))));
  }
  return { width: width + 240, height: height + 280 };
}

export type Bezier = [Point, Point, Point, Point];

/** A calm horizontal S-curve from one point to another, leaving and arriving level. */
export function curve(a: Point, b: Point): Bezier {
  const dx = Math.max(36, Math.abs(b.x - a.x) / 2) * (a.x <= b.x ? 1 : -1);
  return [a, { x: a.x + dx, y: a.y }, { x: b.x - dx, y: b.y }, b];
}

/** A loop out to the right and back, for two points on the same side (cards in one column). */
export function loop(a: Point, b: Point, reach = 48): Bezier {
  const x = Math.max(a.x, b.x) + reach;
  return [a, { x, y: a.y }, { x, y: b.y }, b];
}

export const pathOf = ([a, c1, c2, b]: Bezier): string => `M ${a.x} ${a.y} C ${c1.x} ${c1.y}, ${c2.x} ${c2.y}, ${b.x} ${b.y}`;

/** The middle of the curve: where a line's button sits. */
export const midpoint = ([a, c1, c2, b]: Bezier): Point => ({
  x: (a.x + 3 * c1.x + 3 * c2.x + b.x) / 8,
  y: (a.y + 3 * c1.y + 3 * c2.y + b.y) / 8,
});
