import { expect, test } from "vitest";
import { columnStats, looksLikeId } from "./tableStats";

test("stats skip blanks and text", () => {
  expect(columnStats([[1], [null], [3], ["x"], [8]], 0)).toEqual({ count: 3, sum: 12, mean: 4, min: 1, max: 8, median: 3 });
  expect(columnStats([[1], [2], [3], [10]], 0)?.median).toBe(2.5);
  expect(columnStats([["a"]], 0)).toBeNull();
});

test("ID columns are recognized by name or by being distinct whole numbers", () => {
  expect(looksLikeId("customer_id", [], 0)).toBe(true);
  expect(looksLikeId("orderId", [], 0)).toBe(true);
  const seq = Array.from({ length: 20 }, (_, i) => [i + 1]);
  expect(looksLikeId("n", seq, 0)).toBe(true);
  expect(looksLikeId("units", [[1], [1], [2]], 0)).toBe(false);
});
