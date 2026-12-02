import { expect, test } from "vitest";
import type { DatasetOut } from "../../api/types";
import { refreshFailure } from "./describe";

const at = (h: number, m: number) => {
  const d = new Date();
  d.setHours(h, m, 0, 0);
  return d.toISOString();
};
const snap = (error?: string) => ({ key: "k", source: "db", table: "orders", taken_at: at(14, 14), rows: 1, truncated: false, total_rows: 1, error });
const ds = (snapshots: DatasetOut["snapshots"]): DatasetOut => ({
  id: "D1",
  name: "orders + targets",
  slug: "orders_targets",
  status: "ok",
  rows: 1,
  snapshots,
  updated_at: "",
  recipe: { name: "orders + targets", kind: "join", inputs: [], keys: [], keep: "left", normalize: false },
});

test("refreshFailure says the refresh failed and which snapshot is still shown", () => {
  expect(refreshFailure([ds([snap()]), ds([snap("Database unavailable.")])])).toBe(
    "Couldn't refresh: Database unavailable. Showing the snapshot from 2:14 pm.",
  );
  expect(refreshFailure([ds([snap()])])).toBeNull();
  expect(refreshFailure([])).toBeNull();
});
