import { expect, test } from "vitest";
import type { DashBreakdown, DashScatter, DashTrend } from "../../api/types";
import { withAlpha } from "../../components/chartTheme";
import { breakdownFigure, OTHER_KEY, scatterFigure, trendFigure } from "./figures";
import { formatDelta, formatPeriod, formatValue, measureLabel } from "./format";
import { clearFilters, EMPTY_STATE, filterCount, forTable, removeFilter, setRange, toggleValue, toQuery } from "./query";

test("values format by kind", () => {
  expect(formatValue(4_660_123.4, "money")).toBe("$4.66M");
  expect(formatValue(36.15, "money")).toBe("$36.15");
  expect(formatValue(120, "money")).toBe("$120");
  expect(formatValue(71_630, "count")).toBe("71.6K");
  expect(formatValue(9_999, "count")).toBe("9,999");
  expect(formatValue(0.1234, "percent")).toBe("12.34%");
  expect(formatValue(-2.5, "number")).toBe("−2.5");
  expect(formatValue(null, "number")).toBe("—");
  expect(formatDelta(0.042)).toBe("+4.2%");
  expect(formatDelta(-0.031)).toBe("−3.1%");
  expect(formatDelta(2.5)).toBe("+250%");
});

test("periods read by grain", () => {
  expect(formatPeriod("2024-04-01", "quarter")).toBe("Q2 2024");
  expect(formatPeriod("2024-06-01", "month")).toBe("Jun 2024");
  expect(formatPeriod("2024-06-03", "week")).toBe("Week of Jun 3, 2024");
  expect(formatPeriod("2024-06-03", "year")).toBe("2024");
  expect(measureLabel("unit_price", "mean")).toBe("Average unit price");
  expect(measureLabel("revenue", "count")).toBe("Rows");
});

test("filters toggle per value and drop when empty", () => {
  let s = forTable("files", "orders");
  s = toggleValue(s, "region", "West");
  s = toggleValue(s, "region", "East");
  s = toggleValue(s, "channel", "web");
  expect(s.filters).toEqual([
    { column: "region", values: ["West", "East"] },
    { column: "channel", values: ["web"] },
  ]);
  s = toggleValue(s, "region", "West");
  expect(s.filters[0]).toEqual({ column: "region", values: ["East"] });
  s = toggleValue(s, "region", "East");
  expect(s.filters).toEqual([{ column: "channel", values: ["web"] }]);
  s = setRange(s, ["2024-03-31 18:00:00.5", "2024-03-02 01:00"]);
  expect([s.date_from, s.date_to]).toEqual(["2024-03-02", "2024-03-31"]);
  expect(filterCount(s)).toBe(2);
  expect(toQuery(s)).toEqual({
    source: "files",
    table: "orders",
    filters: [{ column: "channel", values: ["web"] }],
    date_from: "2024-03-02",
    date_to: "2024-03-31",
  });
  expect(filterCount(removeFilter(s, "channel"))).toBe(1);
  expect(filterCount(clearFilters(s))).toBe(0);
  expect(toQuery(EMPTY_STATE)).toEqual({});
});

test("a selection dims the other bars, and Other can't be clicked into a filter", () => {
  const b: DashBreakdown = {
    column: "region",
    bars: [
      { label: "West", value: 10, share: 0.5 },
      { label: "East", value: 6, share: 0.3 },
    ],
    other: 4,
    levels: 5,
    selected: ["East"],
  };
  const trace = breakdownFigure(b, "money", "sum").data.find((t) => t.name === "value") as {
    y: string[];
    customdata: string[][];
    marker: { opacity: number[] };
  };
  expect(trace.y).toEqual(["West", "East", "Other (3)"]);
  expect(trace.marker.opacity).toEqual([0.32, 1, 0.32]);
  expect(trace.customdata[1]).toEqual(["East", "$6.00 · 30.0%"]);
  expect(trace.customdata[2][0]).toBe(OTHER_KEY);
});

test("labels that look like months or numbers stay categories", () => {
  const b: DashBreakdown = {
    column: "order_month",
    bars: [
      { label: "2025-11", value: 5, share: 0.25 },
      { label: "2025-12", value: 7, share: 0.35 },
    ],
    other: null,
    levels: 6,
    selected: [],
    timeline: true,
  };
  const fig = breakdownFigure(b, "money", "sum");
  const value = fig.data.find((t) => t.name === "value") as { y: string[]; marker: { color: string[] } };
  expect(value.y).toEqual(["2025-11", "2025-12"]);
  // On a timeline the latest period leads.
  expect(value.marker.color).toEqual(["var(--accent)@0.5", "var(--accent)"]);
  expect((fig.layout as { yaxis: { type: string } }).yaxis.type).toBe("category");
});

test("the trend dashes a partial last period and shades the date filter", () => {
  const trend: DashTrend = {
    date: "order_date",
    grain: "month",
    split: null,
    series: [{ name: "revenue", points: [["2024-01-01", 1], ["2024-02-01", 2], ["2024-03-01", 3], ["2024-04-01", 0.5]] }],
    min: "2024-01-01",
    max: "2024-04-10",
    partial_last: true,
  };
  const fig = trendFigure(trend, { format: "money", measure: "revenue", agg: "sum", from: "2024-02-01", to: null });
  const [solid, dashed] = fig.data as { x: string[]; line: { dash?: string } }[];
  expect(solid.x).toEqual(["2024-01-01", "2024-02-01", "2024-03-01"]);
  expect(dashed.x).toEqual(["2024-03-01", "2024-04-01"]);
  expect(dashed.line.dash).toBe("dot");
  const shapes = (fig.layout as { shapes: { x0: string; x1: string }[] }).shapes;
  expect([shapes[0].x0, shapes[0].x1]).toEqual(["2024-02-01", "2024-04-10"]);
});

test("the trend's dates stand off the baseline, clear of the value axis's 0", () => {
  const trend: DashTrend = {
    date: "order_date",
    grain: "month",
    split: null,
    series: [{ name: "revenue", points: [["2024-01-01", 0], ["2024-02-01", 2], ["2024-03-01", 3]] }],
    min: "2024-01-01",
    max: "2024-03-31",
    partial_last: false,
  };
  const layout = trendFigure(trend, { format: "money", measure: "revenue", agg: "sum", from: null, to: null }).layout as {
    xaxis: { ticklabelstandoff?: number };
    margin: { b: number };
  };
  expect(layout.xaxis.ticklabelstandoff).toBeGreaterThan(0);
  // The bottom margin grows to make room for the lowered dates.
  expect(layout.margin.b).toBeGreaterThan(32);
});

test("theme colors take an alpha", () => {
  expect(withAlpha("#0071e3", 0.1)).toBe("rgba(0,113,227,0.1)");
  expect(withAlpha("#fff", 0.5)).toBe("rgba(255,255,255,0.5)");
  expect(withAlpha("rgba(120, 120, 128, 0.24)", 0.6)).toBe("rgba(120,120,128,0.6)");
  expect(withAlpha("red", 0.3)).toBe("red");
});

test("the scatter draws in SVG, not a WebGL canvas inside the glass card", () => {
  const s: DashScatter = { x: "units", y: "revenue", r: 0.8, slope: 1, intercept: 0, color: null, n: 2, points: [[1, 2, null], [2, 4, null]] };
  const types = scatterFigure(s).data.map((t) => (t as { type: string }).type);
  expect(types).toEqual(["scatter", "scatter"]); // the points and the trend line
});
