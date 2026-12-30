/** The app's chart look, applied to every Plotly figure on top of what the figure itself says: rounded bars,
 *  a faint dotted value grid and no other chrome, lines with a soft fade beneath, donuts instead of pies.
 *  Only fills in what a figure leaves unset, so a figure's own choices (selection colors, its own fills)
 *  always win. */

import { withAlpha } from "./chartTheme";

type Obj = Record<string, unknown>;
type Trace = Obj & {
  text?: unknown;
  texttemplate?: unknown;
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

// Plotly Express draws scatters of more than a thousand rows with WebGL ("scattergl"); they style the same.
const isScatter = (t: Trace) => (t.type ?? "scatter") === "scatter" || t.type === "scattergl";
const isLine = (t: Trace) => isScatter(t) && (t.mode ?? "lines").includes("lines") && !(t.mode ?? "").includes("markers");
const isPoints = (t: Trace) => isScatter(t) && (t.mode ?? "").includes("markers") && !(t.mode ?? "").includes("lines");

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

/** A d3 number format that reads well for values of this size: 12.8M and 250k for big numbers, 193.2 for
 *  everyday ones, three significant figures for small ones. */
export function valueFormat(values: number[]): string {
  const hi = Math.max(0, ...values.map(Math.abs));
  if (hi >= 10_000) return ".3~s";
  if (hi >= 1) return ",.1~f";
  return ".3~g";
}

/** A few bars carry their values at their tips, so the exact figure reads without hovering. A crowded
 *  row, a stacked or grouped chart, or bars that already label themselves are left alone. */
function labelBars(t: Trace): Trace {
  if (t.text !== undefined || t.texttemplate !== undefined) return t;
  const horizontal = t.orientation === "h";
  const values = numbers(horizontal ? t.x : t.y);
  const count = ((horizontal ? t.x : t.y) ?? []).length;
  if (count === 0 || count > 8 || values.length !== count) return t;
  const axis = horizontal ? "x" : "y";
  return {
    ...t,
    texttemplate: `%{${axis}:${valueFormat(values)}}`,
    textposition: "outside",
    cliponaxis: false,
    textfont: { size: 11 },
  };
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
        return bars.length === 1 ? labelBars(lead(styled as Trace, colors)) : styled;
      }
      case "histogram":
        // Bins sit almost edge to edge, so the shape of the distribution reads as one silhouette.
        return under({ marker: { cornerradius: 2, line: { width: 0 } } }, t);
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
      case "scatter":
      case "scattergl": {
        if (isPoints(t)) {
          // Past a thousand points, big outlined dots pile into a blot; small faint ones show where they gather.
          const dense = ((t.x ?? t.y ?? []) as unknown[]).length > 1000;
          return under({ marker: dense ? { size: 4, opacity: 0.45, line: { width: 0 } } : { size: 8, opacity: 0.8, line: { color: surface, width: 1 } } }, t);
        }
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
    // Histogram bins nearly touch; category bars keep room between them.
    bargap: traces.some((t) => t.type === "histogram") ? 0.04 : 0.32,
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
const YEAR = /^(1[89]|2[01])\d\d$/;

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
  // Bars over years ("2023", 2024) would get a number axis with ticks at 2,023.5; keep them categories.
  const bars = traces.filter((t) => t.type === "bar");
  if (bars.length > 0) {
    const key = bars.every((t) => t.orientation === "h") ? "yaxis" : "xaxis";
    const field = key === "xaxis" ? "x" : "y";
    const values = bars.flatMap((t) => (t[field] as unknown[] | undefined) ?? []);
    if (values.length > 0 && values.length <= 60 && values.every((v) => YEAR.test(String(v)))) {
      const axis = isObj(out[key]) ? (out[key] as Obj) : {};
      if (axis.type === undefined || axis.type === "-") out[key] = { ...axis, type: "category" };
    }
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
  const traces = data.filter(isObj) as Trace[];
  // A pie lists its slices in the legend.
  if (traces.some((t) => t.type === "pie" && t.showlegend !== false && ((t.labels as unknown[] | undefined)?.length ?? 0) > 1)) return true;
  const shown = traces.filter((t) => t.showlegend !== false && t.type !== "pie" && t.type !== "heatmap");
  return shown.length > 1;
}

// Plotly's RdBu diverging scale (correlations ask for it), in either direction: its end colors.
const RDBU_BLUE = "rgb(5,48,97)";
const RDBU_RED = "rgb(103,0,31)";

/** Color scales and color bars in the app's palette. A Plotly red-blue diverging scale becomes one that runs
 *  from `negative` through a near-clear middle to `positive`, the accent, so a correlation of 0.9 reads in the
 *  same blue as everything else that matters. Every color bar gets slim and loses its outline. */
export function themeColorAxis(layout: Obj, theme: { positive: string; negative: string; middle: string; muted: string }): Obj {
  const axis = layout.coloraxis;
  if (!isObj(axis)) return layout;
  const scale = Array.isArray(axis.colorscale) ? (axis.colorscale as [number, string][]) : null;
  const first = scale?.[0]?.[1]?.replace(/\s/g, "");
  const last = scale?.[scale.length - 1]?.[1]?.replace(/\s/g, "");
  const ours = (low: string, high: string) => [[0, low], [0.5, theme.middle], [1, high]];
  const colorscale =
    first === RDBU_BLUE && last === RDBU_RED ? ours(theme.negative, theme.positive) : first === RDBU_RED && last === RDBU_BLUE ? ours(theme.positive, theme.negative) : axis.colorscale;
  const colorbar = { thickness: 10, outlinewidth: 0, len: 0.85, tickfont: { size: 10, color: theme.muted }, ...(isObj(axis.colorbar) ? axis.colorbar : {}) };
  return { ...layout, coloraxis: { ...axis, colorscale, colorbar } };
}

/** A lone donut shows its total in the hole. */
export function donutTotal(data: unknown[], label: string, muted: string): Obj[] | undefined {
  const pies = (data.filter(isObj) as Trace[]).filter((t) => t.type === "pie");
  if (pies.length !== 1 || (data as unknown[]).length !== 1) return undefined;
  const values = numbers(pies[0].values);
  if (values.length === 0 || values.some((v) => v < 0)) return undefined;
  const total = values.reduce((a, b) => a + b, 0);
  const fmt = total >= 10_000 ? `${+(total / (total >= 1e9 ? 1e9 : total >= 1e6 ? 1e6 : 1e3)).toPrecision(3)}${total >= 1e9 ? "B" : total >= 1e6 ? "M" : "k"}` : (+total.toPrecision(4)).toLocaleString();
  return [
    { text: fmt, showarrow: false, x: 0.5, y: 0.53, xref: "paper", yref: "paper", font: { size: 22, color: label } },
    { text: "Total", showarrow: false, x: 0.5, y: 0.42, xref: "paper", yref: "paper", font: { size: 11, color: muted } },
  ];
}
