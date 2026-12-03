import { expect, test } from "vitest";
import { styleLayout, styleTraces } from "./chartStyle";

const SURFACE = "#1c1c1e";
const COLORS = ["#0a84ff"];

test("bars get rounded ends unless the figure sets its own", () => {
  const [plain, own] = styleTraces(
    [
      { type: "bar", x: [1], y: [2] },
      { type: "bar", x: [1], y: [2], marker: { cornerradius: 2, color: "red" } },
    ],
    SURFACE,
    COLORS,
  ) as { marker: { cornerradius: number; color?: string } }[];
  expect(plain.marker.cornerradius).toBe(6);
  expect(own.marker).toEqual({ cornerradius: 2, color: "red", line: { width: 0 } });
});

test("a lone non-negative line gets a fade beneath it; a line with its own fill keeps it", () => {
  const [faded] = styleTraces([{ type: "scatter", mode: "lines", y: [1, 3, 2] }], SURFACE, COLORS) as { fill: string; fillgradient: { colorscale: string[][] } }[];
  expect(faded.fill).toBe("tozeroy");
  expect(faded.fillgradient.colorscale[1][1]).toBe("rgba(10,132,255,0.22)");
  const [own] = styleTraces([{ type: "scatter", mode: "lines", y: [1, 3], fill: "none" }], SURFACE, COLORS) as { fill: string; fillgradient?: unknown }[];
  expect(own.fill).toBe("none");
  expect(own.fillgradient).toBeUndefined();
  const [negative] = styleTraces([{ type: "scatter", mode: "lines", y: [-1, 3] }], SURFACE, COLORS) as { fill?: string }[];
  expect(negative.fill).toBeUndefined();
});

test("pies become donuts and points get a soft outline", () => {
  const [pie, pts] = styleTraces([{ type: "pie" }, { type: "scatter", mode: "markers" }], SURFACE, COLORS) as {
    hole?: number;
    marker: { line: { color: string } };
  }[];
  expect(pie.hole).toBe(0.62);
  expect(pts.marker.line.color).toBe(SURFACE);
});

test("only the value axis keeps a grid, and line charts hover across", () => {
  const colors = { grid: "#333", muted: "#777" };
  const vertical = styleLayout([{ type: "bar" }], colors) as { xaxis: { showgrid: boolean }; yaxis: { showgrid: boolean }; hovermode?: string };
  expect([vertical.xaxis.showgrid, vertical.yaxis.showgrid]).toEqual([false, true]);
  expect(vertical.hovermode).toBeUndefined();
  const horizontal = styleLayout([{ type: "bar", orientation: "h" }], colors) as { xaxis: { showgrid: boolean }; yaxis: { showgrid: boolean } };
  expect([horizontal.xaxis.showgrid, horizontal.yaxis.showgrid]).toEqual([true, false]);
  const heat = styleLayout([{ type: "heatmap" }], colors) as { xaxis: { showgrid: boolean }; yaxis: { showgrid: boolean } };
  expect([heat.xaxis.showgrid, heat.yaxis.showgrid]).toEqual([false, false]);
  expect((styleLayout([{ type: "scatter", mode: "lines" }], colors) as { hovermode: string }).hovermode).toBe("x unified");
});

test("bars over whole years read as categories, not a number line with half-year ticks", () => {
  const colors = { grid: "#333", muted: "#777" };
  const years = styleLayout([{ type: "bar", x: [2023, 2024, 2025], y: [3, 4, 5] }], colors) as { xaxis: { type?: string } };
  expect(years.xaxis.type).toBe("category");
  const sideways = styleLayout([{ type: "bar", orientation: "h", y: [2024, 2025], x: [1, 2] }], colors) as { yaxis: { type?: string } };
  expect(sideways.yaxis.type).toBe("category");
  // Numeric bins (a histogram) stay on a number line.
  const bins = styleLayout([{ type: "bar", x: [0.5, 1.5, 2.5], y: [3, 4, 5] }], colors) as { xaxis: { type?: string } };
  expect(bins.xaxis.type).toBeUndefined();
});

test("a lone bar series leads with its latest period, or else its largest bar", () => {
  const [months] = styleTraces([{ type: "bar", x: ["2025-01", "2025-02", "2025-03"], y: [5, 9, 7] }], SURFACE, COLORS) as { marker: { color: string[] } }[];
  expect(months.marker.color).toEqual(["rgba(10,132,255,0.5)", "rgba(10,132,255,0.5)", "#0a84ff"]);
  const [groups] = styleTraces([{ type: "bar", x: ["North", "South", "East"], y: [5, 9, 7] }], SURFACE, COLORS) as { marker: { color: string[] } }[];
  expect(groups.marker.color[1]).toBe("#0a84ff");
  // Bars that already color themselves, or a series among several, are left alone.
  const [own] = styleTraces([{ type: "bar", x: ["a", "b", "c"], y: [1, 2, 3], marker: { color: ["red", "red", "red"] } }], SURFACE, COLORS) as { marker: { color: string[] } }[];
  expect(own.marker.color).toEqual(["red", "red", "red"]);
});
