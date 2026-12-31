/**
 * Plotly figures for the dashboard, built from the endpoint's chart data. Colors are theme tokens
 * ("var(--accent)", "var(--accent)@0.15") that PlotlyChart resolves when it draws, so light and dark mode both work.
 * Tooltips read pre-formatted text from customdata, so they match the numbers on the cards exactly.
 */
import { rollingAverage } from "./insights";
import type {
  DashAgg,
  DashBreakdown,
  DashCorrelation,
  DashDistribution,
  DashFormat,
  DashPivot,
  DashQuality,
  DashScatter,
  DashTrend,
  PlotlyFigure,
} from "../../api/types";
import { formatExact, formatPeriod, formatValue, human, measureLabel, tickFormat } from "./format";

export const OTHER_KEY = "__other__";
const SERIES = ["var(--accent)", "var(--chart-2)", "var(--chart-3)", "var(--chart-4)", "var(--chart-5)", "var(--chart-6)", "var(--chart-7)", "var(--chart-8)"];
const HOVER = { bgcolor: "var(--raised)", bordercolor: "var(--separator)", font: { color: "var(--label)", size: 12 } };
const BAR_ROW = 30;
/** Vertical, from clear at the baseline (0) to a light accent wash under the line (1). */
const AREA_GRADIENT = { type: "vertical", colorscale: [[0, "var(--accent)@0"], [1, "var(--accent)@0.26"]] };

/** Pixel height for a horizontal bar chart of ``n`` bars. */
export function barHeight(n: number): number {
  return Math.max(140, n * BAR_ROW + 36);
}

// ---------------------------------------------------------------------------------------------- trend

export function trendFigure(
  trend: DashTrend,
  opts: {
    format: DashFormat;
    measure: string | null;
    agg: DashAgg;
    from: string | null;
    to: string | null;
    /** Overlay a trailing average over this many periods (one series only). */
    smooth?: number;
  },
): PlotlyFigure {
  const single = trend.series.length === 1;
  const label = measureLabel(opts.measure, opts.agg);
  const data: Record<string, unknown>[] = [];
  trend.series.forEach((s, i) => {
    const color = SERIES[i % SERIES.length];
    const xs = s.points.map((p) => p[0]);
    const ys = s.points.map((p) => p[1]);
    const text = s.points.map((p) => [formatPeriod(p[0], trend.grain), formatExact(p[1], opts.format)]);
    // The last period is partial when the data stops inside it: draw it dashed so a dip doesn't read as a drop.
    const cut = trend.partial_last && xs.length > 2 ? xs.length - 1 : xs.length;
    const common = {
      type: "scatter",
      mode: "lines",
      name: single ? label : s.name,
      line: { color, width: single ? 2.4 : 1.8, shape: "linear" },
      hovertemplate: single ? "%{customdata[0]}<br><b>%{customdata[1]}</b><extra></extra>" : `${s.name}: <b>%{customdata[1]}</b><extra></extra>`,
    };
    data.push({
      ...common,
      x: xs.slice(0, cut),
      y: ys.slice(0, cut),
      customdata: text.slice(0, cut),
      // One series gets an area that fades from the line down to the baseline.
      ...(single ? { fill: "tozeroy", fillcolor: "var(--accent)@0.10", fillgradient: AREA_GRADIENT } : {}),
    });
    if (cut < xs.length) {
      data.push({
        ...common,
        x: xs.slice(cut - 1),
        y: ys.slice(cut - 1),
        customdata: text.slice(cut - 1),
        line: { ...common.line, dash: "dot" },
        showlegend: false,
        name: `${common.name} (partial)`,
      });
    }
  });
  if (single && opts.smooth && opts.smooth > 1) {
    const s = trend.series[0];
    const full = trend.partial_last && s.points.length > 2 ? s.points.slice(0, -1) : s.points;
    const avg = rollingAverage(full.map((p) => p[1]), opts.smooth);
    data.push({
      type: "scatter",
      mode: "lines",
      name: `${opts.smooth}-period average`,
      x: full.map((p) => p[0]),
      y: avg,
      customdata: full.map((p, i) => [formatPeriod(p[0], trend.grain), formatExact(avg[i], opts.format)]),
      line: { color: "var(--label)@0.55", width: 1.6, dash: "dash", shape: "spline" },
      hovertemplate: `${opts.smooth}-period average: <b>%{customdata[1]}</b><extra></extra>`,
      showlegend: false,
    });
  }
  const shapes =
    opts.from || opts.to
      ? [
          {
            type: "rect",
            xref: "x",
            yref: "paper",
            x0: opts.from ?? trend.min,
            x1: opts.to ?? trend.max,
            y0: 0,
            y1: 1,
            fillcolor: "var(--accent)@0.10",
            line: { width: 0 },
            layer: "below",
          },
        ]
      : [];
  return {
    data,
    layout: {
      margin: { t: 8, r: 8, b: 36, l: 8 },
      dragmode: "select",
      selectdirection: "h",
      hovermode: single ? "closest" : "x unified",
      hoverlabel: HOVER,
      showlegend: !single,
      legend: { orientation: "h", y: 1.12, x: 0, font: { size: 11 } },
      // The dates sit a little below the baseline, so the first one never runs into the value axis's "0".
      xaxis: { type: "date", showgrid: false, fixedrange: true, ticklabelstandoff: 8 },
      yaxis: { ...tickFormat(opts.format), rangemode: "tozero", fixedrange: true, ticklabelstandoff: 6 },
      shapes,
    },
  };
}

// ---------------------------------------------------------------------------------------------- bars

export function breakdownFigure(b: DashBreakdown, format: DashFormat, agg: DashAgg): PlotlyFigure {
  const labels = b.bars.map((x) => x.label);
  const values = b.bars.map((x) => x.value);
  const custom = b.bars.map((x) => [x.label, share(x.share, agg) ? `${formatExact(x.value, format)} · ${share(x.share, agg)}` : formatExact(x.value, format)]);
  const selected = new Set(b.selected.map(String));
  const opacity = b.bars.map((x) => (selected.size === 0 || selected.has(x.label) ? 1 : 0.32));
  // With nothing selected, the leader carries the accent and the rest are softened: the largest group, or
  // on a timeline the latest period.
  const lead = selected.size ? -1 : b.timeline ? b.bars.length - 1 : 0;
  const colors: string[] = labels.map((_, i) => (selected.size || i === lead ? "var(--accent)" : "var(--accent)@0.5"));
  if (b.other != null) {
    labels.push(`Other (${b.levels - b.bars.length})`);
    values.push(b.other);
    custom.push([OTHER_KEY, formatExact(b.other, format)]);
    opacity.push(selected.size ? 0.32 : 1);
    colors.push("var(--tertiary)@0.6");
  }
  const top = Math.max(0, ...values.filter((v): v is number => typeof v === "number"));
  return {
    data: [
      {
        // A faint full-length track behind each bar: reads like a progress bar, and makes the whole row a
        // click target. First, so the overlaid value bar draws over it; no hover card of its own.
        type: "bar",
        name: "track",
        orientation: "h",
        y: labels,
        x: labels.map(() => top),
        customdata: custom,
        marker: { color: "var(--label)@0.06", cornerradius: 6 },
        hoverinfo: "none",
        showlegend: false,
      },
      {
        type: "bar",
        name: "value",
        orientation: "h",
        y: labels,
        x: values,
        customdata: custom,
        marker: { color: colors, opacity, cornerradius: 6 },
        text: values.map((v) => formatValue(v, format)),
        textposition: "outside",
        cliponaxis: false,
        textfont: { size: 11, color: "var(--secondary)" },
        hovertemplate: "%{customdata[0]}: <b>%{customdata[1]}</b><extra></extra>",
      },
    ],
    layout: {
      margin: { t: 4, r: 48, b: 4, l: 8 },
      bargap: 0.38,
      barmode: "overlay",
      showlegend: false,
      hoverlabel: HOVER,
      xaxis: { visible: false, fixedrange: true, rangemode: "tozero" },
      // Category labels such as "2025-10" or "1" would otherwise make Plotly guess a date or number axis.
      yaxis: { type: "category", autorange: "reversed", fixedrange: true, ticks: "", showgrid: false },
    },
  };
}

function share(s: number | null, agg: DashAgg): string | null {
  return s != null && agg !== "mean" ? `${(s * 100).toFixed(1)}%` : null;
}

// ---------------------------------------------------------------------------------------------- distributions

export function histogramFigure(d: DashDistribution, colorIndex: number): PlotlyFigure {
  const color = SERIES[(colorIndex + 1) % SERIES.length];
  const median = d.stats.median;
  return {
    data: [
      {
        type: "bar",
        x: d.bins.map((b) => (b.lo + b.hi) / 2),
        width: d.bins.map((b) => (b.hi - b.lo) * 0.92),
        y: d.bins.map((b) => b.count),
        customdata: d.bins.map((b) => [`${formatValue(b.lo, d.format)} – ${formatValue(b.hi, d.format)}`, b.count.toLocaleString("en-US")]),
        marker: { color, cornerradius: 2 },
        hovertemplate: "%{customdata[0]}<br><b>%{customdata[1]} rows</b><extra></extra>",
      },
    ],
    layout: {
      margin: { t: 4, r: 8, b: 28, l: 8 },
      hoverlabel: HOVER,
      bargap: 0,
      xaxis: { ...tickFormat(d.format), fixedrange: true, showgrid: false },
      yaxis: { tickformat: "~s", fixedrange: true },
      shapes:
        median == null
          ? []
          : [{ type: "line", xref: "x", yref: "paper", x0: median, x1: median, y0: 0, y1: 1, line: { color: "var(--label)@0.55", width: 1.5, dash: "dot" } }],
    },
  };
}

// ---------------------------------------------------------------------------------------------- relationships

export function correlationFigure(c: DashCorrelation): PlotlyFigure {
  const names = c.columns.map(human);
  return {
    data: [
      {
        type: "heatmap",
        x: names,
        y: names,
        z: c.matrix,
        zmin: -1,
        zmax: 1,
        colorscale: [
          [0, "var(--red)"],
          [0.5, "var(--fill)"],
          [1, "var(--accent)"],
        ],
        showscale: false,
        xgap: 2,
        ygap: 2,
        texttemplate: "%{z:.2f}",
        textfont: { size: 11 },
        hovertemplate: "%{y} × %{x}<br>r = <b>%{z:.2f}</b><extra></extra>",
      },
    ],
    layout: {
      margin: { t: 4, r: 4, b: 4, l: 4 },
      hoverlabel: HOVER,
      xaxis: { type: "category", fixedrange: true, side: "bottom", tickangle: -30, showgrid: false, ticks: "" },
      yaxis: { type: "category", fixedrange: true, autorange: "reversed", showgrid: false, ticks: "" },
    },
  };
}

export function scatterFigure(s: DashScatter): PlotlyFigure {
  const groups = new Map<string, [number | null, number | null][]>();
  for (const [x, y, g] of s.points) {
    const key = g ?? "—";
    if (!groups.has(key)) groups.set(key, []);
    groups.get(key)!.push([x, y]);
  }
  // SVG, not WebGL: the backend sends at most 1,500 points, which SVG draws quickly, and a WebGL
  // canvas inside a blurred glass card costs an extra GPU context and compositing on every scroll frame.
  const data: Record<string, unknown>[] = [...groups.entries()].map(([name, pts], i) => ({
    type: "scatter",
    mode: "markers",
    name: s.color ? name : human(s.y),
    x: pts.map((p) => p[0]),
    y: pts.map((p) => p[1]),
    marker: { color: SERIES[i % SERIES.length], size: 5, opacity: 0.55 },
    hovertemplate: `${human(s.x)} %{x}<br>${human(s.y)} %{y}<extra>${s.color ? name : ""}</extra>`,
  }));
  const xs = s.points.map((p) => p[0]).filter((v): v is number => v != null);
  if (s.slope != null && s.intercept != null && xs.length) {
    const lo = Math.min(...xs);
    const hi = Math.max(...xs);
    data.push({
      type: "scatter",
      mode: "lines",
      name: "Trend",
      x: [lo, hi],
      y: [s.intercept + s.slope * lo, s.intercept + s.slope * hi],
      line: { color: "var(--label)@0.5", width: 1.5, dash: "dash" },
      hoverinfo: "skip",
      showlegend: false,
    });
  }
  return {
    data,
    layout: {
      margin: { t: 8, r: 8, b: 36, l: 8 },
      hoverlabel: HOVER,
      showlegend: Boolean(s.color),
      legend: { orientation: "h", y: 1.12, x: 0, font: { size: 11 }, title: { text: s.color ? `${human(s.color)} ` : "" } },
      xaxis: { title: { text: human(s.x), font: { size: 11 } }, tickformat: "~s", fixedrange: true },
      yaxis: { title: { text: human(s.y), font: { size: 11 } }, tickformat: "~s", fixedrange: true },
    },
  };
}

export function pivotFigure(p: DashPivot, format: DashFormat): PlotlyFigure {
  return {
    data: [
      {
        type: "heatmap",
        x: p.cols,
        y: p.rows,
        z: p.matrix,
        text: p.matrix.map((row) => row.map((v) => formatValue(v, format))),
        customdata: p.matrix.map((row) => row.map((v) => formatExact(v, format))),
        texttemplate: "%{text}",
        textfont: { size: 11 },
        colorscale: [
          [0, "var(--accent)@0.06"],
          [1, "var(--accent)@0.95"],
        ],
        showscale: false,
        xgap: 2,
        ygap: 2,
        hoverongaps: false,
        hovertemplate: `%{y} · %{x}<br><b>%{customdata}</b><extra></extra>`,
      },
    ],
    layout: {
      margin: { t: 4, r: 4, b: 4, l: 4 },
      hoverlabel: HOVER,
      xaxis: { fixedrange: true, side: "top", showgrid: false, type: "category", ticks: "" },
      yaxis: { fixedrange: true, autorange: "reversed", showgrid: false, type: "category", ticks: "" },
    },
  };
}

export function missingFigure(q: DashQuality): PlotlyFigure {
  return {
    data: [
      {
        type: "bar",
        orientation: "h",
        y: q.missing.map((m) => human(m.column)),
        x: q.missing.map((m) => m.pct),
        text: q.missing.map((m) => `${(m.pct * 100).toFixed(m.pct < 0.01 ? 2 : 1)}%`),
        textposition: "outside",
        cliponaxis: false,
        textfont: { size: 11, color: "var(--secondary)" },
        marker: { color: "var(--orange)", cornerradius: 3 },
        hovertemplate: "%{y}: <b>%{text}</b> missing<extra></extra>",
      },
    ],
    layout: {
      margin: { t: 4, r: 48, b: 4, l: 8 },
      bargap: 0.3,
      hoverlabel: HOVER,
      xaxis: { visible: false, fixedrange: true, range: [0, Math.max(...q.missing.map((m) => m.pct), 0.05) * 1.15] },
      yaxis: { type: "category", autorange: "reversed", fixedrange: true, showgrid: false },
    },
  };
}
