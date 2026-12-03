import type { Finding } from "../../api/types";

/** What a finding card draws: a line (trends over time, daily series) or bars (groups), with one point in
 *  focus (the latest period, the winner, the top group) and, for daily series, the unusual days marked. */
export type MiniSeries = {
  shape: "line" | "bars" | "hbars";
  points: { label: string; value: number }[];
  focus: number;
  marks: number[];
  format: (v: number) => string;
};

/** Long daily series are thinned to this many points; the spikes survive because each bucket keeps its
 *  marked day, or else the point furthest from the bucket's mean. */
export const MAX_LINE_POINTS = 96;

type Trace = {
  type?: string;
  mode?: string;
  orientation?: string;
  x?: unknown[];
  y?: unknown[];
  name?: string;
  hovertemplate?: string;
};

const compact = new Intl.NumberFormat("en-US", { notation: "compact", maximumFractionDigits: 1 });

/** The measure's name: "revenue" from Plotly's hover template "month=%{x}<br>revenue=%{y}". */
export function measureName(t: { hovertemplate?: string; name?: string }): string {
  const m = /([^>=]*)=%\{(?:y|x)\}(?:<extra>|$)/.exec(t.hovertemplate ?? "");
  return (m?.[1] ?? t.name ?? "").trim();
}

/** "conversion rate (%)" and "% of year" are percentages; anything else reads as a compact number. */
function formatter(t: Trace): (v: number) => string {
  if (measureName(t).includes("%")) return (v) => `${v.toFixed(1)}%`;
  return (v) => (Math.abs(v) >= 1000 ? compact.format(v) : String(Number(v.toFixed(Math.abs(v) < 1 ? 3 : 1))));
}

const num = (v: unknown) => (typeof v === "number" && Number.isFinite(v) ? v : null);

function pairs(labels: unknown[] = [], values: unknown[] = []) {
  const out: { label: string; value: number }[] = [];
  labels.forEach((l, i) => {
    const v = num(values[i]);
    if (v !== null) out.push({ label: String(l), value: v });
  });
  return out;
}

function thin(points: { label: string; value: number }[], keep: ReadonlySet<string>) {
  if (points.length <= MAX_LINE_POINTS) return points;
  const size = points.length / MAX_LINE_POINTS;
  const out: typeof points = [];
  for (let b = 0; b < MAX_LINE_POINTS; b++) {
    const chunk = points.slice(Math.floor(b * size), Math.floor((b + 1) * size));
    if (!chunk.length) continue;
    const kept = chunk.find((p) => keep.has(p.label)); // a marked day always survives its bucket
    if (kept) {
      out.push(kept);
      continue;
    }
    const mean = chunk.reduce((s, p) => s + p.value, 0) / chunk.length;
    out.push(chunk.reduce((best, p) => (Math.abs(p.value - mean) > Math.abs(best.value - mean) ? p : best)));
  }
  return out;
}

const argmax = (ps: { value: number }[]) => ps.reduce((best, p, i) => (p.value > ps[best].value ? i : best), 0);

/** The mini chart for a finding, or null when its chart has nothing a small drawing can show. */
export function miniSeries(f: Finding): MiniSeries | null {
  const traces = (f.chart?.data ?? []) as Trace[];
  const main = traces[0];
  if (!main) return null;
  const format = formatter(main);

  if (main.type === "bar" && main.orientation === "h") {
    // Drivers: x is the strength, y the factor; strongest first.
    const points = pairs(main.y, main.x).sort((a, b) => b.value - a.value);
    return points.length ? { shape: "hbars", points, focus: 0, marks: [], format } : null;
  }

  if (main.type === "bar") {
    const points = pairs(main.x, main.y);
    if (points.length < 2) return null;
    const named = String(f.metrics.top_level ?? f.metrics.peak_quarter ?? "");
    const at = points.findIndex((p) => p.label === named);
    // A trend reads left to right, so it draws as a line ending on the latest period.
    if (f.kind === "trend") return { shape: "line", points, focus: points.length - 1, marks: [], format };
    return { shape: "bars", points, focus: at >= 0 ? at : argmax(points), marks: [], format };
  }

  // A daily line, with the unusual days (the second trace) marked on it.
  const unusual = new Set((traces[1]?.x ?? []).map(String));
  const points = thin(pairs(main.x, main.y), unusual);
  if (points.length < 2) return null;
  const marks = points.flatMap((p, i) => (unusual.has(p.label) ? [i] : []));
  // The biggest spike, when the finding names it; else the last day.
  const spike = points.findIndex((p) => p.label === String(f.metrics.spike_date ?? ""));
  return { shape: "line", points, focus: spike >= 0 ? spike : points.length - 1, marks, format };
}
