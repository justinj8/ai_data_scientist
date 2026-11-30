import { expect, test } from "vitest";
import type { Briefing, BriefingStatus, Finding, SourceOut } from "../../api/types";
import {
  briefingPhase,
  dataSignature,
  hasData,
  insightBlock,
  metricRows,
  moreLabel,
  shouldPoll,
  visibleFindings,
} from "./briefingState";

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

test("metric rows are labelled in sentence case and formatted", () => {
  const rows = metricRows({
    lift_pts: 1.5234,
    p_value: 0.00012,
    n: 120000,
    significant: true,
    groups: ["A", "B"],
    nested: [{ a: 1 }],
  });
  expect(rows).toEqual([
    { label: "Lift pts", value: "1.523" },
    { label: "P value", value: "0.00012" },
    { label: "N", value: "120,000" },
    { label: "Significant", value: "Yes" },
    { label: "Groups", value: "A, B" },
  ]);
});

test("the pinned block is the chart, else the number", () => {
  const chart = { data: [{ type: "bar" }] };
  expect(insightBlock(finding(1, { chart }))).toEqual({ type: "chart", figure: chart, title: "Finding 1" });
  expect(insightBlock(finding(2))).toEqual({ type: "metrics", items: [{ label: "Label 2", value: "2%" }] });
});
