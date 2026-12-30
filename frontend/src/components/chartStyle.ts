/** The app's chart look, applied to every Plotly figure on top of what the figure itself says: rounded bars,
 *  a faint dotted value grid and no other chrome, lines with a soft fade beneath, donuts instead of pies.
 *  Only fills in what a figure leaves unset, so a figure's own choices (selection colors, its own fills)
 *  always win. */

import { withAlpha } from "./chartTheme";

type Obj = Record<string, unknown>;
type Trace = Obj & {
  type?: string;
  mode?: string;
  orientation?: string;
  x?: unknown[];
  y?: unknown[];
  marker?: Obj;
  line?: Obj;
  hovertemplate?: unknown;
};

const isObj = (v: unknown): v is Obj => typeof v === "object" && v !== null && !Array.isArray(v);
/** `base` with `over` laid on top, one level deep for nested objects. */
const under = (base: Obj, over: unknown): Obj => {
  if (!isObj(over)) return base;
  const out: Obj = { ...base };
  for (const [k, v] of Object.entries(over)) out[k] = isObj(v) && isObj(base[k]) ? { ...(base[k] as Obj), ...v } : v;
  return out;
};

/** A raw column name ("order_date", "revenue") as a label ("Order date", "Revenue"). Anything that already
 *  reads as words (spaces, capitals, punctuation) is left as it is. */
export function humanize(name: string): string {
  if (!/^[a-z][a-z0-9_]*$/.test(name)) return name;
  const words = name.replace(/_+/g, " ").trim();
  return words.charAt(0).toUpperCase() + words.slice(1);
}

const numbers = (v: unknown): number[] => (Array.isArray(v) ? v.filter((x): x is number => typeof x === "number" && Number.isFinite(x)) : []);

/** Plotly Express hovers read "region=West<br>revenue=193.2041". Rewrite them as "Region  West" over a bold,
 *  rounded "Revenue  193.2": labels in words, the value that matters in bold, thousands separated. Templates
 *  in any other shape are the figure's own and stay as they are. */
export function tidyHover(t: Trace): string | undefined {
  const tpl = t.hovertemplate;
  if (typeof tpl !== "string") return undefined;
  const m = /^(.*?)(<extra>.*<\/extra>)?$/s.exec(tpl);
  const parts = (m?.[1] ?? tpl).split("<br>");
  if (!parts.every((p) => /^[^=<>%]+=%\{[^}]+\}$/.test(p))) return undefined;
  const horizontal = t.orientation === "h";
  const valueKey = horizontal ? "x" : "y";
  // Rounded to two places with separators, but only for values big enough that two places keep them exact.
  const vals = numbers(t[valueKey]);
  const big = vals.length > 0 && Math.max(...vals.map(Math.abs)) >= 10;
  const lines = parts.map((p) => {
    const [key, ref] = [p.slice(0, p.indexOf("=")), p.slice(p.indexOf("=") + 1)];
    const field = ref.slice(2, -1);
    const value = field === valueKey && big ? `%{${field}:,.2~f}` : ref;
    return field === valueKey ? `${humanize(key)}  <b>${value}</b>` : `${humanize(key)}  ${value}`;
  });
  return lines.join("<br>") + (m?.[2] ?? "<extra></extra>");
}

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
    const hover = tidyHover(raw as Trace);
    const t = (hover ? { ...raw, hovertemplate: hover } : raw) as Trace;
    switch (t.type ?? "scatter") {
      case "bar": {
        const styled = under({ marker: { cornerradius: 6, line: { width: 0 } } }, t);
        return bars.length === 1 ? lead(styled as Trace, colors) : styled;
      }
      case "heatmap":
        return under({ xgap: 2, ygap: 2 }, t);
      case "box": {
        // Plotly's boxes are hollow outlines over a cloud of full-size outlier dots, which on a few thousand
        // rows reads as noise. A tinted box with a firm edge, and outliers as small faint points.
        const color = typeof t.marker?.color === "string" ? (t.marker.color as string) : (colors[0] ?? "#0071e3");
        return under({ line: { width: 1.5 }, fillcolor: withAlpha(color, 0.2), marker: { size: 3, opacity: 0.4 }, whiskerwidth: 0.4 }, t);
      }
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
    // The category axis's labels stand a little off the plot, so its first label never touches the value
    // axis's "0" in the corner.
    ...(valueAxis ? {} : { ticklabelstandoff: 4 }),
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

const ISO_DATE = /^\d{4}-\d{2}(-\d{2})?([T ][\d:.]+Z?)?$/;
const titleText = (t: unknown): string | undefined =>
  typeof t === "string" ? t : isObj(t) && typeof t.text === "string" ? t.text : undefined;
const withText = (t: unknown, text: string | undefined): unknown => (isObj(t) ? { ...t, text } : { text });

/** Words for the labels Plotly Express takes straight from column names: axis and legend titles read
 *  "Order date" rather than "order_date". An axis of dates or periods drops its title ("month" under
 *  Jan 2023, Jul 2023 says nothing), and so does a legend titled by its one column when the chart has a
 *  title that names the split ("… by channel"). */
export function tidyLayout(layout: Obj, data: unknown[]): Obj {
  const traces = data.filter(isObj) as Trace[];
  const out: Obj = { ...layout };
  const chartTitle = (titleText(layout.title) ?? "").toLowerCase();
  for (const key of ["xaxis", "yaxis"] as const) {
    const axis = layout[key];
    if (!isObj(axis)) continue;
    const text = titleText(axis.title);
    if (text === undefined) continue;
    const field = key === "xaxis" ? "x" : "y";
    const labels = traces.flatMap((t) => ((t[field] as unknown[] | undefined) ?? []).slice(0, 50));
    const dates = labels.length > 0 && labels.every((v) => typeof v === "string" && (ISO_DATE.test(v) || PERIOD.test(v)));
    out[key] = { ...axis, title: withText(axis.title, dates ? undefined : humanize(text)) };
  }
  const legend = layout.legend;
  if (isObj(legend)) {
    const text = titleText(legend.title);
    if (text !== undefined) {
      const named = chartTitle.includes(` by ${text.toLowerCase().replace(/_/g, " ")}`);
      out.legend = { ...legend, title: withText(legend.title, named ? undefined : humanize(text)) };
    }
  }
  return out;
}

/** Whether the chart will draw a legend: more than one trace that shows in it. */
export function hasLegend(data: unknown[], layout: Obj | undefined): boolean {
  if (layout?.showlegend === false) return false;
  const shown = (data.filter(isObj) as Trace[]).filter((t) => t.showlegend !== false && t.type !== "pie" && t.type !== "heatmap");
  return shown.length > 1;
}
