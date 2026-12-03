import type { PlotlyFigure } from "../api/types";

// Accent first, then calm system hues; each is a theme token (--chart-2 … --chart-8) so dark mode gets its own.
const CHART_TOKENS = ["--accent", "--chart-2", "--chart-3", "--chart-4", "--chart-5", "--chart-6", "--chart-7", "--chart-8"];
const LIGHT_FALLBACK = ["#0071e3", "#5856d6", "#30b0c7", "#ff9500", "#af52de", "#34c759", "#ff2d55", "#8e8e93"];

export function colorway(): string[] {
  return CHART_TOKENS.map((name, i) => cssVar(name) || LIGHT_FALLBACK[i]);
}

// Plotly Express hard-codes its default palette into each trace; map it onto ours.
const PLOTLY_DEFAULTS = ["#636efa", "#ef553b", "#00cc96", "#ab63fa", "#ffa15a", "#19d3f3", "#ff6692", "#b6e880"];

/** "#rrggbb", "#rgb" or "rgb(…)" with an alpha, as rgba(); anything else unchanged. */
export function withAlpha(color: string, alpha: number): string {
  const c = color.trim();
  const hex = /^#([0-9a-f]{3}|[0-9a-f]{6})$/i.exec(c);
  if (hex) {
    const h = hex[1].length === 3 ? [...hex[1]].map((x) => x + x).join("") : hex[1];
    const [r, g, b] = [0, 2, 4].map((i) => parseInt(h.slice(i, i + 2), 16));
    return `rgba(${r},${g},${b},${alpha})`;
  }
  const rgb = /^rgba?\(\s*([\d.]+)[\s,]+([\d.]+)[\s,]+([\d.]+)/i.exec(c);
  return rgb ? `rgba(${rgb[1]},${rgb[2]},${rgb[3]},${alpha})` : c;
}

// A figure may name theme colors as "var(--token)" or "var(--token)@0.2" (with an alpha), resolved at draw time,
// so charts built on the client follow light and dark mode.
const TOKEN = /^var\((--[\w-]+)\)(?:@([\d.]+))?$/;

function resolveToken(value: string): string {
  const m = TOKEN.exec(value);
  if (!m) return value;
  const fallback = m[1] === "--accent" ? LIGHT_FALLBACK[0] : "#8e8e93";
  const color = cssVar(m[1]) || fallback;
  return m[2] ? withAlpha(color, Number(m[2])) : color;
}

export function recolor<T>(value: T, colors: string[]): T {
  if (typeof value === "string") {
    if (value.startsWith("var(")) return resolveToken(value) as T;
    const i = PLOTLY_DEFAULTS.indexOf(value.toLowerCase());
    return (i === -1 ? value : colors[i % colors.length]) as T;
  }
  if (Array.isArray(value)) return value.map((v) => recolor(v, colors)) as T;
  if (value && typeof value === "object") {
    return Object.fromEntries(Object.entries(value).map(([k, v]) => [k, recolor(v, colors)])) as T;
  }
  return value;
}

export function cssVar(name: string): string {
  return getComputedStyle(document.documentElement).getPropertyValue(name).trim();
}

/** A figure with its theme tokens replaced by the current colors (for a copy that leaves the app, e.g. a pin). */
export function resolveFigure(figure: PlotlyFigure): PlotlyFigure {
  return recolor(figure, colorway());
}

