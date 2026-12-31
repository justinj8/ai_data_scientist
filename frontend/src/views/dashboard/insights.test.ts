import { expect, test } from "vitest";
import type { DashBreakdown, DashTrend } from "../../api/types";
import { concentration, direction, rollingAverage, trendSummary } from "./insights";

const trend = (ys: number[], partial = false, extra?: number[]): DashTrend => ({
  date: "d",
  grain: "month",
  split: extra ? "s" : null,
  series: [
    { name: "a", points: ys.map((y, i) => [`2024-${String(i + 1).padStart(2, "0")}-01`, y]) },
    ...(extra ? [{ name: "b", points: extra.map((y, i) => [`2024-${String(i + 1).padStart(2, "0")}-01`, y] as [string, number]) }] : []),
  ],
  min: "2024-01-01",
  max: "2024-12-01",
  partial_last: partial,
});

test("a steady rise is summed up, best and worst found, and the partial month left out", () => {
  const s = trendSummary(trend([10, 12, 14, 16, 3], true))!;
  expect(s.periods).toBe(4);
  expect(s.change).toBeCloseTo(0.6);
  expect(s.slope).toBeCloseTo(2);
  expect(s.r2).toBeCloseTo(1);
  expect(s.best.value).toBe(16);
  expect(s.worst.value).toBe(10);
  expect(direction(s)).toBe("rising");
});

test("noise reads as flat, and split series are summed per period", () => {
  expect(direction(trendSummary(trend([10, 14, 9, 13, 10, 14]))!)).toBe("flat");
  expect(trendSummary(trend([1, 2, 3], false, [1, 1, 1]))!.last.value).toBe(4);
  expect(trendSummary(trend([1, 2]))).toBeNull();
});

test("a rolling average waits for a full window", () => {
  expect(rollingAverage([3, 6, 9, 12], 3)).toEqual([null, null, 6, 9]);
  expect(rollingAverage([3, null, 9, 12], 2)).toEqual([null, null, null, 10.5]);
});

test("concentration counts the fewest bars that make half the total", () => {
  const b = (shares: number[], timeline = false): DashBreakdown => ({
    column: "c",
    bars: shares.map((s, i) => ({ label: `v${i}`, value: s, share: s })),
    other: null,
    levels: shares.length,
    selected: [],
    timeline,
  });
  expect(concentration(b([0.4, 0.2, 0.2, 0.2]))).toEqual({ half: 2, halfShare: 0.6000000000000001, lead: 1 });
  expect(concentration(b([0.4, 0.2, 0.2], true))).toBeNull();
});
