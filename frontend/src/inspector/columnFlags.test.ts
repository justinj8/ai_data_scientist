import { expect, test } from "vitest";
import { columnFlag, completeness } from "./columnFlags";

const col = (semantic: string, missing_pct: number, n_unique: number) => ({ name: "c", semantic, missing_pct, n_unique });

test("columns that need care are flagged, the worst problem first", () => {
  expect(columnFlag(col("categorical", 80, 1))?.label).toBe("One value");
  expect(columnFlag(col("numeric", 60, 40))?.label).toBe("Mostly empty");
  expect(columnFlag(col("id", 0, 5000))).toBeNull();
  expect(columnFlag(col("numeric", 2, 300))).toBeNull();
});

test("completeness is the share of all cells filled", () => {
  expect(completeness([col("numeric", 0, 3), col("text", 50, 3)])).toBeCloseTo(0.75);
  expect(completeness([])).toBeNull();
});
