import { expect, test } from "vitest";
import type { Finding } from "../../api/types";
import { parseFigure } from "../../ui/entrance";
import { MAX_LINE_POINTS, measureName, miniSeries } from "./miniSeries";

const finding = (kind: Finding["kind"], data: unknown[], metrics: Finding["metrics"] = {}): Finding => ({
  id: "f",
  kind,
  label: "L",
  value: "1",
  title: "T",
  text: "S",
  metrics,
  evidence: {},
  chart: { data: data as Record<string, unknown>[] },
  importance: 1,
  source: "files",
  table: "orders",
  method: "m",
});

test("a trend draws as a line ending on the latest period, in compact numbers", () => {
  const s = miniSeries(
    finding("trend", [{ type: "bar", x: ["Jan", "Feb", "Mar"], y: [348_687, 327_797, 361_503], hovertemplate: "month=%{x}<br>revenue=%{y}<extra></extra>" }]),
  )!;
  expect(s.shape).toBe("line");
  expect(s.focus).toBe(2);
  // The %{x} placeholders in the hover template are not a percent unit.
  expect(s.format(361_503)).toBe("361.5K");
});

test("group bars focus the named top group; percentage measures keep their unit", () => {
  const s = miniSeries(
    finding("group_difference", [{ type: "bar", x: ["A", "B", "C"], y: [1, 9, 3], hovertemplate: "region=%{x}<br>% of year=%{y}<extra></extra>" }], {
      top_level: "C",
    }),
  )!;
  expect(s.shape).toBe("bars");
  expect(s.focus).toBe(2);
  expect(s.format(22.28)).toBe("22.3%");
});

test("drivers draw as horizontal bars, strongest first", () => {
  const s = miniSeries(finding("drivers", [{ type: "bar", orientation: "h", x: [0.02, 0.4, 0.1], y: ["nps", "plan", "tenure"] }]))!;
  expect(s.shape).toBe("hbars");
  expect(s.points.map((p) => p.label)).toEqual(["plan", "tenure", "nps"]);
});

test("a long daily series is thinned but keeps every unusual day and focuses the biggest spike", () => {
  const days = Array.from({ length: 1000 }, (_, i) => `d${i}`);
  const y = days.map((_, i) => (i === 500 ? 90 : i === 700 ? 60 : 10));
  const s = miniSeries(
    finding("anomalies", [{ type: "scatter", mode: "lines", x: days, y }, { type: "scatter", mode: "markers", x: ["d500", "d700"], y: [90, 60] }], {
      spike_date: "d500",
    }),
  )!;
  expect(s.points.length).toBeLessThanOrEqual(MAX_LINE_POINTS);
  expect(s.marks.map((i) => s.points[i].label)).toEqual(["d500", "d700"]);
  expect(s.points[s.focus].label).toBe("d500");
});

test("findings without a drawable chart get none", () => {
  expect(miniSeries({ ...finding("data_quality", []), chart: null })).toBeNull();
  expect(miniSeries(finding("ab_test", [{ type: "bar", x: ["A"], y: [1] }]))).toBeNull();
});

test("the measure name comes from the hover template", () => {
  expect(measureName({ hovertemplate: "variant=%{x}<br>conversion rate (%)=%{y}<extra></extra>" })).toBe("conversion rate (%)");
  expect(measureName({ name: "revenue" })).toBe("revenue");
});

test("figures keep their sign, unit, decimals and grouping", () => {
  expect(parseFigure("+6.9%")).toEqual({ prefix: "+", value: 6.9, decimals: 1, grouped: false, suffix: "%" });
  expect(parseFigure("$1,204.50 total")).toEqual({ prefix: "$", value: 1204.5, decimals: 2, grouped: true, suffix: " total" });
  expect(parseFigure("n/a")).toBeNull();
});
