import type { BriefingStatus, Finding, SourceOut, UIBlock } from "../../api/types";

export type BriefingPhase = "nodata" | "reading" | "ready" | "error";

/** Cards shown before "Show N more findings". */
export const FIRST_FINDINGS = 3;
/** How often to re-read the briefing status while a build runs. A build takes 1 to 3 seconds and each check is
 * a few milliseconds of server time, so a short interval shows the briefing up to a second sooner. */
export const POLL_MS = 500;
/** How long "empty" (a build that should be starting) is polled before it is shown as an error. */
export const EMPTY_POLL_LIMIT_MS = 60_000;
export const STALLED_MESSAGE = "The briefing didn't start. Try again, or ask a question about your data.";

/**
 * Which screen the Briefing shows. A build in progress ("running", or "empty" while the backend starts one)
 * reads as "reading" even when an older briefing exists, so out-of-date numbers are never on screen.
 * `stalled` means "empty" has lasted longer than EMPTY_POLL_LIMIT_MS: the build never started.
 */
export function briefingPhase(status: BriefingStatus | undefined, hasData: boolean, stalled = false): BriefingPhase {
  if (!hasData) return "nodata";
  if (!status) return "reading";
  if (status.state === "error") return "error";
  if (status.state === "ready" && status.briefing) return "ready";
  if (status.state === "empty" && stalled) return "error";
  return "reading";
}

/** Poll while a build runs, and while "empty" with data (GET just scheduled one) until that stalls. */
export function shouldPoll(status: BriefingStatus | undefined, hasData: boolean, stalled = false): boolean {
  if (!status) return false;
  return status.state === "running" || (status.state === "empty" && hasData && !stalled);
}

export function visibleFindings(findings: Finding[], expanded: boolean): Finding[] {
  return expanded ? findings : findings.slice(0, FIRST_FINDINGS);
}

/** Seconds before card `index` starts its entrance: a beat after the headline, then one card after another.
 *  Cards revealed by "Show more" start their own sequence instead of waiting behind the first row. */
export function enterDelay(index: number): number {
  return 0.08 + (index % FIRST_FINDINGS) * 0.06;
}

export function moreLabel(n: number): string {
  if (n <= 0) return "";
  return `Show ${n} more ${n === 1 ? "finding" : "findings"}`;
}

/** Whether any source has a readable table. */
export function hasData(sources: SourceOut[]): boolean {
  return sources.some((s) => s.status === "ok" && s.tables.length > 0);
}

/** Changes whenever a source, its status, a table or a row count changes. */
export function dataSignature(sources: SourceOut[]): string {
  return sources
    .map((s) => `${s.name}:${s.status}:${s.tables.map((t) => `${t.name}=${t.row_count ?? "?"}`).join(",")}`)
    .join("|");
}

type Row = { label: string; value: string };
type Metrics = Finding["metrics"];

const integerFormat = new Intl.NumberFormat("en-US");
const compactFormat = new Intl.NumberFormat("en-US", { notation: "compact", maximumSignificantDigits: 3 });

const num = (m: Metrics, k: string): number | undefined => {
  const v = m[k];
  return typeof v === "number" && Number.isFinite(v) ? v : undefined;
};
const str = (m: Metrics, k: string): string | undefined => {
  const v = m[k];
  return typeof v === "string" || typeof v === "number" ? String(v) : undefined;
};
const signed = (v: number, digits: number) => `${v >= 0 ? "+" : "-"}${Math.abs(v).toFixed(digits)}`;
const pct = (v: number, digits = 1) => `${v.toFixed(digits)}%`;
const words = (name: string) => name.replace(/[_\s]+/g, " ").trim();
const pValue = (p: number) => (p < 0.001 ? "< 0.001" : String(Number(p.toPrecision(2))));

/** Rows for each finding kind, in the order they read best; a missing metric just drops its row. */
const KIND_ROWS: Record<Finding["kind"], (m: Metrics, f: Finding) => (Row | null)[]> = {
  trend: (m) => {
    const growth = num(m, "growth_pct");
    const cur = num(m, "current");
    const prev = num(m, "previous");
    return [
      growth !== undefined ? { label: "Change", value: `${signed(growth, 1)}%` } : null,
      cur !== undefined && m.period !== undefined ? { label: `${str(m, "period")} total`, value: compactFormat.format(cur) } : null,
      prev !== undefined && m.previous_period !== undefined
        ? { label: `${str(m, "previous_period")} total`, value: compactFormat.format(prev) }
        : null,
    ];
  },
  seasonality: (m) => {
    const share = num(m, "peak_share_pct");
    const weekend = num(m, "weekend_diff_pct");
    return [
      m.peak_quarter !== undefined && share !== undefined
        ? { label: "Busiest quarter", value: `${str(m, "peak_quarter")} · ${pct(share, 0)} of ${str(m, "year")}` }
        : null,
      weekend !== undefined ? { label: "Weekends vs weekdays", value: `${signed(weekend, 0)}%` } : null,
    ];
  },
  anomalies: (m) => {
    const count = num(m, "count");
    const value = num(m, "spike_value");
    const expected = num(m, "spike_expected");
    return [
      count !== undefined ? { label: "Unusual days", value: integerFormat.format(count) } : null,
      value !== undefined && expected !== undefined
        ? {
            label: value >= expected ? "Largest spike" : "Sharpest drop",
            value: `${str(m, "spike_date")}: ${compactFormat.format(value)} vs ${compactFormat.format(expected)} expected`,
          }
        : null,
    ];
  },
  group_difference: (m) => {
    const ratio = num(m, "ratio_pct");
    const top = num(m, "top_mean");
    const rest = num(m, "rest_mean");
    const p = num(m, "p_value");
    const explained = num(m, "variance_explained");
    return [
      ratio !== undefined ? { label: "Difference", value: `${signed(ratio, 0)}%` } : null,
      top !== undefined && rest !== undefined
        ? { label: "Average", value: `${compactFormat.format(top)} vs ${compactFormat.format(rest)} for the rest` }
        : null,
      p !== undefined ? { label: "p-value", value: pValue(p) } : null,
      explained !== undefined ? { label: "Variance explained", value: pct(explained * 100) } : null,
    ];
  },
  drivers: (m, f) => {
    const rate = num(m, "rate_pct");
    const drivers = Array.isArray(m.top_drivers) ? m.top_drivers.map((d) => words(String(d))) : [];
    const auc = num(m, "auc");
    const base = num(m, "baseline_auc");
    const weakP = num(m, "weak_p_value");
    return [
      rate !== undefined ? { label: `${f.label} rate`, value: pct(rate) } : null,
      drivers.length ? { label: "Top drivers", value: drivers.join(", ") } : null,
      auc !== undefined ? { label: "AUC", value: `${auc.toFixed(2)} vs ${(base ?? 0.5).toFixed(2)} baseline` } : null,
      m.weak_factor !== undefined
        ? { label: "Little difference", value: `${words(String(m.weak_factor))}${weakP !== undefined ? ` (p = ${pValue(weakP)})` : ""}` }
        : null,
    ];
  },
  ab_test: (m) => {
    const lift = num(m, "abs_lift_pts");
    const lo = num(m, "ci_low_pts");
    const hi = num(m, "ci_high_pts");
    const conf = num(m, "confidence_pct") ?? 95;
    const control = num(m, "rate_control_pct");
    const variant = num(m, "rate_variant_pct");
    const p = num(m, "p_value");
    const ci = lo !== undefined && hi !== undefined ? ` (${conf}% CI ${lo.toFixed(1)} – ${hi.toFixed(1)})` : "";
    return [
      lift !== undefined ? { label: "Lift", value: `${signed(lift, 2)} pts${ci}` } : null,
      control !== undefined ? { label: `Control ${str(m, "control") ?? ""}`.trim(), value: pct(control) } : null,
      variant !== undefined ? { label: `Variant ${str(m, "variant") ?? ""}`.trim(), value: pct(variant) } : null,
      p !== undefined ? { label: "p-value", value: pValue(p) } : null,
      typeof m.srm_detected === "boolean"
        ? { label: "Sample ratio mismatch", value: m.srm_detected ? "Detected" : "None" }
        : null,
    ];
  },
  data_quality: (m) => {
    const n = num(m, "warning_count");
    return [
      n !== undefined ? { label: "Warnings", value: integerFormat.format(n) } : null,
      typeof m.severe === "boolean" ? { label: "Heavy missing data", value: m.severe ? "Yes" : "No" } : null,
    ];
  },
};

/** "Rows read" when the finding came from part of a table (the backend only sends these for a sample). */
function sampleRow(m: Metrics): Row | null {
  const read = num(m, "sample_rows");
  if (read === undefined) return null;
  const total = num(m, "total_rows");
  return {
    label: "Rows read",
    value: total !== undefined ? `${integerFormat.format(read)} of ${integerFormat.format(total)}` : `First ${integerFormat.format(read)}`,
  };
}

/** The finding's supporting numbers as plain label/value rows with units; internal keys are never shown. */
export function metricRows(f: Finding): Row[] {
  const build = KIND_ROWS[f.kind];
  const rows = build ? build(f.metrics, f) : [];
  return [...rows, sampleRow(f.metrics)].filter((r): r is Row => r !== null);
}

/** What "Pin to Board" saves: the chart, or the card's number when the finding has no chart. */
export function insightBlock(f: Finding): UIBlock {
  if (f.chart) return { type: "chart", figure: f.chart, title: f.title };
  return { type: "metrics", items: [{ label: f.label, value: f.value }] };
}
