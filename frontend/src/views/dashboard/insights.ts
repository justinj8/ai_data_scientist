/** Small analyses the dashboard draws from what it already has: no extra queries. */

import type { DashBreakdown, DashTrend } from "../../api/types";

export type TrendSummary = {
  /** Periods used: the partial last period is left out, so a month in progress doesn't read as a drop. */
  periods: number;
  first: { period: string; value: number };
  last: { period: string; value: number };
  /** last against first, as a fraction; null when the first is zero. */
  change: number | null;
  mean: number;
  best: { period: string; value: number };
  worst: { period: string; value: number };
  /** Least-squares slope per period, and how much of the movement the straight line explains (R²). */
  slope: number;
  r2: number;
};

/** One series: the trend's only series, or with a split, the periods summed across series. */
function combined(trend: DashTrend): [string, number][] {
  const totals = new Map<string, number>();
  const order: string[] = [];
  for (const s of trend.series) {
    for (const [p, v] of s.points) {
      if (!totals.has(p)) order.push(p);
      totals.set(p, (totals.get(p) ?? 0) + (v ?? 0));
    }
  }
  order.sort();
  return order.map((p) => [p, totals.get(p) ?? 0]);
}

export function trendSummary(trend: DashTrend): TrendSummary | null {
  let points = combined(trend);
  if (trend.partial_last && points.length > 2) points = points.slice(0, -1);
  if (points.length < 3) return null;
  const n = points.length;
  const ys = points.map((p) => p[1]);
  const mean = ys.reduce((a, b) => a + b, 0) / n;
  const xMean = (n - 1) / 2;
  let sxy = 0;
  let sxx = 0;
  ys.forEach((y, i) => {
    sxy += (i - xMean) * (y - mean);
    sxx += (i - xMean) ** 2;
  });
  const slope = sxy / sxx;
  const ssTot = ys.reduce((a, y) => a + (y - mean) ** 2, 0);
  const ssRes = ys.reduce((a, y, i) => a + (y - (mean + slope * (i - xMean))) ** 2, 0);
  let best = 0;
  let worst = 0;
  ys.forEach((y, i) => {
    if (y > ys[best]) best = i;
    if (y < ys[worst]) worst = i;
  });
  const at = (i: number) => ({ period: points[i][0], value: ys[i] });
  return {
    periods: n,
    first: at(0),
    last: at(n - 1),
    change: ys[0] === 0 ? null : (ys[n - 1] - ys[0]) / Math.abs(ys[0]),
    mean,
    best: at(best),
    worst: at(worst),
    slope,
    r2: ssTot === 0 ? 0 : Math.max(0, 1 - ssRes / ssTot),
  };
}

/** How steady the direction is, in words, from the fit. A line that explains under a fifth of the movement
 *  is no direction at all. */
export function direction(s: TrendSummary): "rising" | "falling" | "flat" {
  if (s.r2 < 0.2 || Math.abs(s.slope) < Math.abs(s.mean) * 0.002) return "flat";
  return s.slope > 0 ? "rising" : "falling";
}

/** A trailing average over `window` points; the first window - 1 points have none (null). */
export function rollingAverage(ys: (number | null)[], window: number): (number | null)[] {
  return ys.map((_, i) => {
    if (i < window - 1) return null;
    const slice = ys.slice(i - window + 1, i + 1);
    if (slice.some((v) => v == null)) return null;
    return (slice as number[]).reduce((a, b) => a + b, 0) / window;
  });
}

/** How much of the total the biggest values hold: the fewest bars that make up at least half, and the
 *  leader's margin over the runner-up. Shares come from the response, so "Other" counts toward the total. */
export function concentration(b: DashBreakdown): { half: number; halfShare: number; lead: number | null } | null {
  if (b.timeline) return null;
  const shares = b.bars.map((x) => x.share).filter((s): s is number => s != null && s >= 0);
  if (shares.length < 3) return null;
  const sorted = [...shares].sort((a, c) => c - a);
  let sum = 0;
  let half = 0;
  while (half < sorted.length && sum < 0.5) sum += sorted[half++];
  if (sum < 0.5) return null;
  return { half, halfShare: sum, lead: sorted[1] > 0 ? sorted[0] / sorted[1] - 1 : null };
}
