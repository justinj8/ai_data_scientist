import { expect, test } from "vitest";
import type { MapCard, MapLink } from "../../api/types";
import { autoLayout, CARD_W, cardHeight, cardKey } from "./layout";

const col = (name: string, key_like = false) => ({ name, type: "text" as const, key_like });

const card = (source: string, table: string, extra: Partial<MapCard> = {}): MapCard => ({
  source,
  kind: "file",
  dialect: "duckdb",
  table,
  name: table,
  rows: 10,
  columns: [col("id", true), col("name")],
  status: "ok",
  ...extra,
});

const combined = (slug: string, id: string): MapCard =>
  card("combined", slug, { kind: "combined", dataset_id: id, name: slug.replace(/_/g, " ") });

const input = (id: string, from: MapCard, to: MapCard): MapLink => ({
  dataset_id: id,
  kind: "input",
  from: { source: from.source, table: from.table },
  to: { source: to.source, table: to.table },
});

type Box = { x: number; y: number; w: number; h: number };
const overlaps = (a: Box, b: Box) => a.x < b.x + b.w && b.x < a.x + a.w && a.y < b.y + b.h && b.y < a.y + a.h;

test("cardKey joins source and table", () => {
  expect(cardKey(card("files", "orders"))).toBe("files.orders");
});

test("autoLayout places sources in columns and combined last without overlap", () => {
  const orders = card("shop", "orders", { kind: "database", columns: Array.from({ length: 20 }, (_, i) => col(`c${i}`)) });
  const customers = card("shop", "customers", { kind: "database" });
  const targets = card("files", "targets");
  const sales = card("files", "sales");
  const late = combined("sales_x_customers", "D2"); // its first input (sales) comes after orders' first input
  const early = combined("orders_x_targets", "D1");
  const cards = [orders, customers, targets, sales, late, early];
  const links = [input("D2", sales, late), input("D2", customers, late), input("D1", orders, early), input("D1", targets, early)];

  const pos = autoLayout(cards, links);

  // one column per source, left to right in the order sources appear
  expect(pos["shop.orders"].x).toBe(pos["shop.customers"].x);
  expect(pos["files.targets"].x).toBe(pos["files.sales"].x);
  expect(pos["files.targets"].x).toBeGreaterThanOrEqual(pos["shop.orders"].x + CARD_W);
  // combined cards share a final column, ordered by their first input
  expect(pos["combined.orders_x_targets"].x).toBe(pos["combined.sales_x_customers"].x);
  expect(pos["combined.orders_x_targets"].x).toBeGreaterThanOrEqual(pos["files.targets"].x + CARD_W);
  expect(pos["combined.orders_x_targets"].y).toBeLessThan(pos["combined.sales_x_customers"].y);
  // a card's height follows its columns (12 shown, then "N more"): the tall orders card pushes customers down
  expect(pos["shop.customers"].y).toBeGreaterThanOrEqual(pos["shop.orders"].y + cardHeight(orders));

  const boxes = cards.map((c) => ({ ...pos[cardKey(c)], w: CARD_W, h: cardHeight(c) }));
  for (let i = 0; i < boxes.length; i++) {
    for (let j = i + 1; j < boxes.length; j++) expect(overlaps(boxes[i], boxes[j])).toBe(false);
  }
});

test("saved positions override auto layout, and auto-placed cards stay clear of them", () => {
  const a = card("files", "a");
  const b = card("files", "b");
  const c = card("files", "c");
  const auto = autoLayout([a, b, c], []);
  // "c" was dragged onto the spot where "b" would land
  const saved = { "files.c": auto["files.b"], "files.a": { x: 600, y: 400 } };
  const pos = autoLayout([a, b, c], [], saved);
  expect(pos["files.a"]).toEqual({ x: 600, y: 400 });
  expect(pos["files.c"]).toEqual(auto["files.b"]);
  const box = (k: string) => ({ ...pos[k], w: CARD_W, h: cardHeight(b) });
  expect(overlaps(box("files.b"), box("files.c"))).toBe(false);
  expect(overlaps(box("files.b"), box("files.a"))).toBe(false);
});

test("cardHeight grows with expanded columns, snapshots and problems", () => {
  const many = card("files", "wide", { columns: Array.from({ length: 30 }, (_, i) => col(`c${i}`)) });
  expect(cardHeight(many, true)).toBeGreaterThan(cardHeight(many));
  const db = card("shop", "orders", { kind: "database" });
  const snap = { key: "k", source: "shop", table: "orders", taken_at: "2026-11-30T14:14:00Z", rows: 10, truncated: false, total_rows: 10 };
  expect(cardHeight({ ...db, snapshot: snap })).toBeGreaterThan(cardHeight(db));
});
