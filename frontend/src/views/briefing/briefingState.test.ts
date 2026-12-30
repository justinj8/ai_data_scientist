import { expect, test } from "vitest";
import type { Briefing, BriefingStatus, Finding, SourceOut } from "../../api/types";
import {
  briefingPhase,
  EMPTY_POLL_LIMIT_MS,
  dataSignature,
  enterDelay,
  hasData,
  insightBlock,
  metricRows,
  moreLabel,
  shouldPoll,
  visibleFindings,
} from "./briefingState";
import { acceptedFiles } from "./dropFiles";

const finding = (i: number, extra: Partial<Finding> = {}): Finding => ({
  id: `f${i}`,
  kind: "trend",
  label: `Label ${i}`,
  value: `${i}%`,
  title: `Finding ${i}`,
  text: `Text ${i}`,
  metrics: {},
  evidence: {},
  chart: null,
  importance: 1 / (i + 1),
  source: "files",
  table: "orders",
  method: "Year over year",
  ...extra,
});
const seven = Array.from({ length: 7 }, (_, i) => finding(i));
const b: Briefing = {
  fingerprint: "x",
  created_at: "2026-11-30T10:00:00Z",
  headline: "Revenue grew 8.5% in 2025.",
  subtitle: "Driven by the West.",
  findings: seven,
  worded_by: "template",
};

test("phases", () => {
  expect(briefingPhase(undefined, false)).toBe("nodata");
  expect(briefingPhase({ state: "running" } as BriefingStatus, true)).toBe("reading");
  expect(briefingPhase({ state: "empty" } as BriefingStatus, true)).toBe("reading");
  expect(briefingPhase({ state: "ready", briefing: b } as BriefingStatus, true)).toBe("ready");
});

test("more phases: no data wins, a missing status reads, errors surface", () => {
  expect(briefingPhase({ state: "ready", briefing: b, error: null }, false)).toBe("nodata");
  expect(briefingPhase(undefined, true)).toBe("reading");
  expect(briefingPhase({ state: "error", briefing: null, error: "boom" }, true)).toBe("error");
  expect(briefingPhase({ state: "ready", briefing: null, error: null }, true)).toBe("reading");
  // A rebuild in progress hides the stale briefing rather than showing out-of-date numbers.
  expect(briefingPhase({ state: "running", briefing: b, error: null }, true)).toBe("reading");
});

test("three cards then more", () => {
  expect(visibleFindings(seven, false)).toHaveLength(3);
  expect(visibleFindings(seven, true)).toHaveLength(7);
  expect(visibleFindings(seven.slice(0, 2), false)).toHaveLength(2);
  expect(moreLabel(4)).toBe("Show 4 more findings");
  expect(moreLabel(1)).toBe("Show 1 more finding");
  expect(moreLabel(0)).toBe("");
});

test("polls while running, and while empty with data (a build is starting)", () => {
  expect(shouldPoll({ state: "running", briefing: null, error: null }, true)).toBe(true);
  expect(shouldPoll({ state: "empty", briefing: null, error: null }, true)).toBe(true);
  expect(shouldPoll({ state: "empty", briefing: null, error: null }, false)).toBe(false);
  expect(shouldPoll({ state: "ready", briefing: b, error: null }, true)).toBe(false);
  expect(shouldPoll({ state: "error", briefing: null, error: "x" }, true)).toBe(false);
  expect(shouldPoll(undefined, true)).toBe(false);
});

test("an empty briefing that never starts stops polling after the limit and reads as an error", () => {
  const empty: BriefingStatus = { state: "empty", briefing: null, error: null };
  expect(EMPTY_POLL_LIMIT_MS).toBeLessThanOrEqual(60_000);
  expect(shouldPoll(empty, true, true)).toBe(false);
  expect(shouldPoll({ state: "running", briefing: null, error: null }, true, true)).toBe(true);
  expect(briefingPhase(empty, true, true)).toBe("error");
  expect(briefingPhase(empty, true, false)).toBe("reading");
  expect(briefingPhase({ state: "ready", briefing: b, error: null }, true, true)).toBe("ready");
});

const src = (name: string, rows: number, status: "ok" | "unavailable" = "ok"): SourceOut => ({
  name,
  kind: "file",
  status,
  tables: [{ name: "orders", columns: [], row_count: rows }],
});

test("data presence and signature", () => {
  expect(hasData([])).toBe(false);
  expect(hasData([src("db", 5, "unavailable")])).toBe(false);
  expect(hasData([{ ...src("files", 1), tables: [] }])).toBe(false);
  expect(hasData([src("files", 10)])).toBe(true);
  expect(dataSignature([src("files", 10)])).toBe(dataSignature([src("files", 10)]));
  expect(dataSignature([src("files", 10)])).not.toBe(dataSignature([src("files", 11)]));
  expect(dataSignature([src("files", 10)])).not.toBe(dataSignature([src("files", 10, "unavailable")]));
});

const rows = (kind: Finding["kind"], metrics: Finding["metrics"], extra: Partial<Finding> = {}) =>
  metricRows(finding(0, { kind, metrics, ...extra }));

test("A/B rows read as lift, rates, p-value and sample ratio", () => {
  expect(
    rows("ab_test", {
      abs_lift: 0.0096, abs_lift_pts: 0.96, ci_low_pts: 0.1234, ci_high_pts: 1.81, confidence_pct: 95,
      rate_control_pct: 10.04, rate_variant_pct: 11.0, p_value: 0.012, srm_detected: false, control: "A", variant: "B",
    }),
  ).toEqual([
    { label: "Lift", value: "+0.96 pts (95% CI 0.1 – 1.8)" },
    { label: "Control A", value: "10.0%" },
    { label: "Variant B", value: "11.0%" },
    { label: "p-value", value: "0.012" },
    { label: "Sample ratio mismatch", value: "None" },
  ]);
});

test("driver rows name the rate, drivers and AUC against the baseline", () => {
  expect(
    rows(
      "drivers",
      {
        rate: 0.199, rate_pct: 19.9, top_drivers: ["last_login_days", "tenure_months"], auc: 0.8312, baseline_auc: 0.5,
        target: "churned", weak_factor: "region", weak_p_value: 0.42,
      },
      { label: "Churn" },
    ),
  ).toEqual([
    { label: "Churn rate", value: "19.9%" },
    { label: "Top drivers", value: "last login days, tenure months" },
    { label: "AUC", value: "0.83 vs 0.50 baseline" },
    { label: "Little difference", value: "region (p = 0.42)" },
  ]);
});

test("group, trend, seasonality, anomaly and data-quality rows hide internal keys", () => {
  expect(
    rows("group_difference", {
      group_col: "region", top_level: "West", ratio: 1.11, ratio_pct: 11.2, top_mean: 193.2, rest_mean: 174.05,
      p_value: 0.00001, effect_size: 0.05, variance_explained: 0.0028,
    }),
  ).toEqual([
    { label: "Difference", value: "+11%" },
    { label: "Average", value: "193 vs 174 for the rest" },
    { label: "p-value", value: "< 0.001" },
    { label: "Variance explained", value: "0.3%" },
  ]);
  expect(
    rows("trend", {
      growth: 0.085, growth_pct: 8.5, current: 4_660_000, previous: 4_295_000, period: "2025",
      previous_period: "2024", period_type: "year",
    }),
  ).toEqual([
    { label: "Change", value: "+8.5%" },
    { label: "2025 total", value: "4.66M" },
    { label: "2024 total", value: "4.3M" },
  ]);
  expect(
    rows("seasonality", {
      peak_quarter: "Q4", peak_share: 0.31, peak_share_pct: 31.2, year: "2024", weekend_ratio: 1.2, weekend_diff_pct: 20.4,
    }),
  ).toEqual([
    { label: "Busiest quarter", value: "Q4 · 31% of 2024" },
    { label: "Weekends vs weekdays", value: "+20%" },
  ]);
  expect(rows("anomalies", { count: 17, spike_date: "2025-11-28", spike_value: 45210, spike_expected: 12100 })).toEqual([
    { label: "Unusual days", value: "17" },
    { label: "Largest spike", value: "2025-11-28: 45.2K vs 12.1K expected" },
  ]);
  expect(rows("data_quality", { warning_count: 6, severe: false })).toEqual([
    { label: "Warnings", value: "6" },
    { label: "Heavy missing data", value: "No" },
  ]);
});

test("rows from a sample say how much was read; missing metrics are skipped", () => {
  expect(rows("trend", { growth_pct: -3.25, sample_rows: 50000, total_rows: 1200000 })).toEqual([
    { label: "Change", value: "-3.3%" },
    { label: "Rows read", value: "50,000 of 1,200,000" },
  ]);
  expect(rows("drivers", { rate_pct: 5, sample_rows: 50000 }, { label: "Fraud" })).toEqual([
    { label: "Fraud rate", value: "5.0%" },
    { label: "Rows read", value: "First 50,000" },
  ]);
});

test("the pinned block is the chart, else the number", () => {
  const chart = { data: [{ type: "bar" }] };
  expect(insightBlock(finding(1, { chart }))).toEqual({ type: "chart", figure: chart, title: "Finding 1" });
  expect(insightBlock(finding(2))).toEqual({ type: "metrics", items: [{ label: "Label 2", value: "2%" }] });
});

test("cards enter one after another, and Show more starts a new sequence", () => {
  expect([0, 1, 2].map(enterDelay)).toEqual([0.08, 0.14, 0.2]);
  expect(enterDelay(3)).toBe(enterDelay(0));
  expect(enterDelay(4)).toBe(enterDelay(1));
});

test("dropped files keep CSV and Excel and name the rest", () => {
  const f = (name: string) => new File([""], name);
  const { ok, skipped } = acceptedFiles([f("a.csv"), f("B.XLSX"), f("c.xls"), f("notes.txt"), f("d.tsv"), f("e.xlsm"), f("deck.pdf")]);
  expect(ok.map((x) => x.name)).toEqual(["a.csv", "B.XLSX", "notes.txt", "d.tsv", "e.xlsm"]);
  expect(skipped).toEqual(["c.xls", "deck.pdf"]);
});
