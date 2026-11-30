import type { BriefingStatus, Finding, SourceOut, UIBlock } from "../../api/types";

export type BriefingPhase = "nodata" | "reading" | "ready" | "error";

/** Cards shown before "Show N more findings". */
export const FIRST_FINDINGS = 3;
/** How often to re-read the briefing status while a build runs. */
export const POLL_MS = 1500;

/**
 * Which screen the Briefing shows. A build in progress ("running", or "empty" while the backend starts one)
 * reads as "reading" even when an older briefing exists, so out-of-date numbers are never on screen.
 */
export function briefingPhase(status: BriefingStatus | undefined, hasData: boolean): BriefingPhase {
  if (!hasData) return "nodata";
  if (!status) return "reading";
  if (status.state === "error") return "error";
  if (status.state === "ready" && status.briefing) return "ready";
  return "reading";
}

/** Poll while a build runs, and while "empty" with data (GET just scheduled one). */
export function shouldPoll(status: BriefingStatus | undefined, hasData: boolean): boolean {
  if (!status) return false;
  return status.state === "running" || (status.state === "empty" && hasData);
}

export function visibleFindings(findings: Finding[], expanded: boolean): Finding[] {
  return expanded ? findings : findings.slice(0, FIRST_FINDINGS);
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

const numberFormat = new Intl.NumberFormat("en-US", { maximumSignificantDigits: 4 });
const integerFormat = new Intl.NumberFormat("en-US");

function humanize(key: string): string {
  const words = key.replace(/[_-]+/g, " ").trim();
  return words.charAt(0).toUpperCase() + words.slice(1);
}

function formatValue(v: unknown): string | null {
  if (typeof v === "boolean") return v ? "Yes" : "No";
  if (typeof v === "number") {
    if (!Number.isFinite(v)) return null;
    return Number.isInteger(v) ? integerFormat.format(v) : numberFormat.format(v);
  }
  if (typeof v === "string") return v;
  if (Array.isArray(v)) {
    const parts = v.map(formatValue);
    return parts.length > 0 && parts.every((p) => p !== null) && v.every((x) => typeof x !== "object") ? parts.join(", ") : null;
  }
  return null;
}

/** The finding's supporting numbers as label/value rows; nested or non-finite values are left out. */
export function metricRows(metrics: Finding["metrics"]): { label: string; value: string }[] {
  const rows: { label: string; value: string }[] = [];
  for (const [key, raw] of Object.entries(metrics)) {
    const value = formatValue(raw);
    if (value !== null) rows.push({ label: humanize(key), value });
  }
  return rows;
}

/** What "Pin to Board" saves: the chart, or the card's number when the finding has no chart. */
export function insightBlock(f: Finding): UIBlock {
  if (f.chart) return { type: "chart", figure: f.chart, title: f.title };
  return { type: "metrics", items: [{ label: f.label, value: f.value }] };
}
