import { expect, test } from "vitest";
import { reorder } from "./reorder";

test("reorder moves and keeps identity when unchanged", () => {
  expect(reorder(["a", "b", "c"], "a", "c")).toEqual(["b", "c", "a"]);
  const ids = ["a", "b"];
  expect(reorder(ids, "a", "a")).toBe(ids);
});

test("reorder moves backwards and ignores unknown ids", () => {
  expect(reorder(["a", "b", "c"], "c", "a")).toEqual(["c", "a", "b"]);
  const ids = ["a", "b"];
  expect(reorder(ids, "a", "zzz")).toBe(ids);
  expect(reorder(ids, "zzz", "a")).toBe(ids);
});
