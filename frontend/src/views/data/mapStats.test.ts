import { expect, test } from "vitest";
import type { MapCard } from "../../api/types";
import { mapSummary } from "./mapStats";

const card = (name: string, rows: number | null, types: MapCard["columns"][number]["type"][], key = false): MapCard => ({
  source: "files",
  kind: "file",
  dialect: "duckdb",
  table: name,
  name,
  rows,
  columns: types.map((type, i) => ({ name: `c${i}`, type, key_like: key && i === 0 })),
  status: "ok",
});

test("the map sums rows, columns by type, ID columns and combined datasets", () => {
  const s = mapSummary(
    [card("orders", 75, ["number", "date", "text"], true), card("customers", 25, ["number", "bool"], true), card("db", null, ["text"])],
    [
      { dataset_id: "d1", kind: "input", from: { source: "a", table: "b" }, to: { source: "c", table: "d" } },
      { dataset_id: "d1", kind: "input", from: { source: "e", table: "f" }, to: { source: "c", table: "d" } },
    ],
  );
  expect(s).toMatchObject({ tables: 3, rows: 100, unknownRows: 1, columns: 6, keys: 2, links: 1 });
  expect(s.types).toEqual({ number: 2, text: 2, date: 1, bool: 1 });
  expect(s.largest).toEqual({ name: "orders", share: 0.75 });
});
