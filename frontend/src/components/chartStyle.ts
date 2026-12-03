/** The app's chart look, applied to every Plotly figure on top of what the figure itself says: rounded bars,
 *  a faint dotted value grid and no other chrome, lines with a soft fade beneath, donuts instead of pies.
 *  Only fills in what a figure leaves unset, so a figure's own choices (selection colors, its own fills)
 *  always win. */

import { withAlpha } from "./chartTheme";

type Obj = Record<string, unknown>;
type Trace = Obj & { type?: string; mode?: string; orientation?: string; y?: unknown[]; marker?: Obj; line?: Obj };

const isObj = (v: unknown): v is Obj => typeof v === "object" && v !== null && !Array.isArray(v);
/** `base` with `over` laid on top, one level deep for nested objects. */
const under = (base: Obj, over: unknown): Obj => {
  if (!isObj(over)) return base;
  const out: Obj = { ...base };
  for (const [k, v] of Object.entries(over)) out[k] = isObj(v) && isObj(base[k]) ? { ...(base[k] as Obj), ...v } : v;
  return out;
};

const isLine = (t: Trace) => (t.type ?? "scatter") === "scatter" && (t.mode ?? "lines").includes("lines") && !(t.mode ?? "").includes("markers");
const isPoints = (t: Trace) => (t.type ?? "scatter") === "scatter" && (t.mode ?? "").includes("markers") && !(t.mode ?? "").includes("lines");

// "2025", "2025-03", "Q4", "March 2025", "2025-03-01": labels that read as periods rather than groups.
const PERIOD = /^(\d{4}([-/]\d{1,2}([-/]\d{1,2})?)?|Q[1-4]( \d{4})?|[A-Z][a-z]+ \d{4})$/;

/** A lone bar series in one color: the bar that matters keeps the color, the rest soften. That's the latest
 *  period when the bars are periods, else the largest. */
function lead(t: Trace, colors: string[]): Trace {
  const color = t.marker?.color;
  if ((color !== undefined && typeof color !== "string") || Array.isArray(t.marker?.opacity)) return t;
  const horizontal = t.orientation === "h";
  const labels = ((horizontal ? t.y : t.x) ?? []) as unknown[];
  const values = ((horizontal ? t.x : t.y) ?? []) as unknown[];
  if (values.length < 3) return t;
  const base = (color as string | undefined) ?? colors[0] ?? "#0071e3";
  const periods = labels.every((l) => PERIOD.test(String(l)));
  let at = values.length - 1;
  if (!periods) {
    let best = -Infinity;
    values.forEach((v, i) => {
      if (typeof v === "number" && v > best) {
        best = v;
        at = i;
      }
    });
  }
  return { ...t, marker: { ...t.marker, color: values.map((_, i) => (i === at ? base : withAlpha(base, 0.5))) } };
}

/** Trace defaults, for traces whose theme colors are already resolved. `surface` is the color behind the
 *  chart (marker outlines blend into it); `colors` is the colorway, for a line that names no color. */
export function styleTraces(data: unknown[], surface: string, colors: string[]): unknown[] {
  const traces = data.filter(isObj) as Trace[];
  const lines = traces.filter(isLine);
  const bars = traces.filter((t) => t.type === "bar");
  return data.map((raw) => {
    if (!isObj(raw)) return raw;
    const t = raw as Trace;
    switch (t.type ?? "scatter") {
      case "bar": {
        const styled = under({ marker: { cornerradius: 6, line: { width: 0 } } }, t);
        return bars.length === 1 ? lead(styled as Trace, colors) : styled;
      }
      case "heatmap":
        return under({ xgap: 2, ygap: 2 }, t);
      case "pie":
        return under({ hole: 0.62, sort: false, marker: { line: { color: surface, width: 2 } } }, t);
      case "scatter": {
        if (isPoints(t)) return under({ marker: { size: 8, opacity: 0.8, line: { color: surface, width: 1 } } }, t);
        if (!isLine(t)) return t;
        const base: Obj = { line: { width: 2.4 } };
        // A lone line over non-negative values gets a fade beneath it, as the trends do.
        const ys = (t.y ?? []).filter((v): v is number => typeof v === "number");
        if (lines.length === 1 && t.fill === undefined && ys.length > 1 && Math.min(...ys) >= 0) {
          const color = typeof t.line?.color === "string" ? (t.line.color as string) : (colors[0] ?? "#0071e3");
          base.fill = "tozeroy";
          base.fillgradient = { type: "vertical", colorscale: [[0, withAlpha(color, 0)], [1, withAlpha(color, 0.22)]] };
        }
        return under(base, t);
      }
      default:
        return t;
    }
  });
}

/** Axis and layout defaults: the value axis keeps a faint dotted grid, the category axis keeps none, and
 *  neither draws lines, ticks or zero lines. Line charts read across with one unified hover. */
export function styleLayout(data: unknown[], colors: { grid: string; muted: string }): Obj {
  const traces = data.filter(isObj) as Trace[];
  const horizontal = traces.some((t) => t.type === "bar" && t.orientation === "h");
  const grids = !traces.some((t) => t.type === "heatmap" || t.type === "pie");
  const lineChart = traces.length > 0 && traces.every(isLine);
  // Bars over whole years (2023, 2024, 2025) are periods, not a number line: on a linear axis Plotly would add
  // ticks like "2,023.5". Histogram bins and other numeric bars keep their number line.
  const bars = traces.filter((t) => t.type === "bar");
  const yearBars =
    bars.length > 0 &&
    bars.every((t) => {
      const labels = ((horizontal ? t.y : t.x) ?? []) as unknown[];
      return labels.length > 0 && labels.every((v) => typeof v === "number" && Number.isInteger(v) && v >= 1800 && v <= 2200);
    });
  const axis = (valueAxis: boolean): Obj => ({
    ...(yearBars && !valueAxis ? { type: "category" } : {}),
    showgrid: grids && valueAxis,
    gridcolor: colors.grid,
    griddash: "dot",
    gridwidth: 1,
    zeroline: false,
    showline: false,
    ticks: "",
    ticklen: 0,
    tickfont: { size: 11, color: colors.muted },
    title: { font: { size: 11, color: colors.muted } },
    ...(lineChart && !valueAxis
      ? { showspikes: true, spikemode: "across", spikesnap: "cursor", spikethickness: 1, spikedash: "dot", spikecolor: colors.muted }
      : {}),
  });
  return {
    xaxis: axis(horizontal),
    yaxis: axis(!horizontal),
    bargap: 0.32,
    ...(lineChart ? { hovermode: "x unified" } : {}),
  };
}

export { under as layer };
