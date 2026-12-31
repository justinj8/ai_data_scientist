import { expect, test } from "vitest";
import { donutTotal, hasLegend, humanize, styleLayout, styleTraces, themeColorAxis, tidyHover, tidyLayout, valueFormat } from "./chartStyle";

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

test("column names read as words; anything already worded stays", () => {
  expect(humanize("order_date")).toBe("Order date");
  expect(humanize("revenue")).toBe("Revenue");
  expect(humanize("Revenue ($)")).toBe("Revenue ($)");
  expect(humanize("avgRevenue")).toBe("avgRevenue");
});

test("Plotly Express hovers get worded labels and a bold, rounded value", () => {
  const hover = tidyHover({ type: "bar", x: ["East"], y: [193.2041], hovertemplate: "region=%{x}<br>revenue=%{y}<extra></extra>" });
  expect(hover).toBe("Region  %{x}<br>Revenue  <b>%{y:,.2~f}</b><extra></extra>");
  // Small values keep full precision; a horizontal bar's value is on x.
  expect(tidyHover({ type: "bar", y: [0.012], hovertemplate: "rate=%{y}" })).toBe("Rate  <b>%{y}</b><extra></extra>");
  expect(tidyHover({ type: "bar", orientation: "h", x: [500], hovertemplate: "n=%{x}<br>g=%{y}" })).toBe(
    "N  <b>%{x:,.2~f}</b><br>G  %{y}<extra></extra>",
  );
  // A template of the figure's own is left alone.
  expect(tidyHover({ type: "bar", hovertemplate: "%{x}: <b>%{y}</b><extra></extra>" })).toBeUndefined();
});

test("boxes are tinted and their outliers small", () => {
  const [box] = styleTraces([{ type: "box", marker: { color: "#0a84ff" } }], SURFACE, COLORS) as { fillcolor: string; marker: { size: number } }[];
  expect(box.fillcolor).toBe("rgba(10,132,255,0.2)");
  expect(box.marker.size).toBe(3);
});

test("axis titles read as words, a date axis drops its title, and a legend named in the title drops its own", () => {
  const data = [
    { type: "scatter", mode: "lines", x: ["2023-01", "2023-02"], y: [1, 2] },
    { type: "scatter", mode: "lines", x: ["2023-01", "2023-02"], y: [3, 4] },
  ];
  const out = tidyLayout(
    { title: { text: "Monthly revenue by channel" }, xaxis: { title: { text: "month" } }, yaxis: { title: { text: "revenue" } }, legend: { title: { text: "channel" } } },
    data,
  ) as { xaxis: { title: { text?: string } }; yaxis: { title: { text?: string } }; legend: { title: { text?: string } } };
  expect(out.xaxis.title.text).toBeUndefined();
  expect(out.yaxis.title.text).toBe("Revenue");
  expect(out.legend.title.text).toBeUndefined();
  const groups = tidyLayout({ xaxis: { title: { text: "region" } }, legend: { title: { text: "sales_channel" } } }, [{ type: "bar", x: ["East"] }]) as {
    xaxis: { title: { text?: string } };
    legend: { title: { text?: string } };
  };
  expect(groups.xaxis.title.text).toBe("Region");
  expect(groups.legend.title.text).toBe("Sales channel");
  expect(hasLegend(data, {})).toBe(true);
  expect(hasLegend([data[0]], {})).toBe(false);
  expect(hasLegend(data, { showlegend: false })).toBe(false);
});

test("a few lone bars carry their values; a crowded or labelled row doesn't", () => {
  const [few] = styleTraces([{ type: "bar", x: ["a", "b", "c"], y: [2_100_000, 787_000, 5_050_000] }], SURFACE, COLORS) as { texttemplate?: string; textposition?: string }[];
  expect(few.texttemplate).toBe("%{y:.3~s}");
  expect(few.textposition).toBe("outside");
  const many = Array.from({ length: 12 }, (_, i) => i);
  const [crowded] = styleTraces([{ type: "bar", x: many, y: many }], SURFACE, COLORS) as { texttemplate?: string }[];
  expect(crowded.texttemplate).toBeUndefined();
  const [own] = styleTraces([{ type: "bar", x: ["a", "b", "c"], y: [1, 2, 3], text: ["x", "y", "z"] }], SURFACE, COLORS) as { texttemplate?: string }[];
  expect(own.texttemplate).toBeUndefined();
  expect([valueFormat([193.2]), valueFormat([0.12]), valueFormat([25_000])]).toEqual([",.1~f", ".3~g", ".3~s"]);
});

test("histograms close their gaps, and big WebGL scatters get small faint points", () => {
  const colors = { grid: "#333", muted: "#777" };
  expect((styleLayout([{ type: "histogram" }], colors) as { bargap: number }).bargap).toBe(0.04);
  const xs = Array.from({ length: 1500 }, (_, i) => i);
  const [dense] = styleTraces([{ type: "scattergl", mode: "markers", x: xs, y: xs }], SURFACE, COLORS) as { marker: { size: number; opacity: number } }[];
  expect(dense.marker).toMatchObject({ size: 4, opacity: 0.45 });
});

test("Plotly's red-blue correlation scale takes the app's colors and a slim bar", () => {
  const theme = { positive: "#0a84ff", negative: "#ffad33", middle: "#eee", muted: "#777" };
  const rdbuR = [[0, "rgb(5,48,97)"], [0.5, "rgb(247,247,247)"], [1, "rgb(103,0,31)"]];
  const out = themeColorAxis({ coloraxis: { colorscale: rdbuR, cmin: -1, cmax: 1 } }, theme) as { coloraxis: { colorscale: unknown[]; colorbar: { thickness: number } } };
  expect(out.coloraxis.colorscale).toEqual([[0, "#ffad33"], [0.5, "#eee"], [1, "#0a84ff"]]);
  expect(out.coloraxis.colorbar.thickness).toBe(10);
  const viridis = [[0, "#440154"], [1, "#fde725"]];
  expect((themeColorAxis({ coloraxis: { colorscale: viridis } }, theme) as { coloraxis: { colorscale: unknown } }).coloraxis.colorscale).toBe(viridis);
});

test("a lone donut shows its total, and a pie counts as having a legend", () => {
  const pie = { type: "pie", labels: ["a", "b"], values: [8_000_000, 4_800_000] };
  expect(donutTotal([pie], "#000", "#777")?.map((a) => a.text)).toEqual(["12.8M", "Total"]);
  expect(donutTotal([pie, pie], "#000", "#777")).toBeUndefined();
  expect(hasLegend([pie], {})).toBe(true);
});

test("bars over years keep a category axis", () => {
  const out = tidyLayout({}, [{ type: "bar", x: ["2023", "2024", "2025"], y: [1, 2, 3] }]);
  expect((out.xaxis as { type: string }).type).toBe("category");
  expect(tidyLayout({}, [{ type: "bar", x: [1, 2, 3], y: [1, 2, 3] }]).xaxis).toBeUndefined();
});
