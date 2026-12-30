import { expect, test } from "vitest";
import type { Insight } from "../../api/types";
import { boardSummary, boardSpan } from "./boardSummary";

const ins = (type: string, note: string | null = null, created_at = "2026-12-01T00:00:00Z") =>
  ({ id: type, title: "", block: { type } as Insight["block"], note, order: 0, created_at }) as Insight;

test("the board's contents are summed up in words", () => {
  expect(boardSummary([ins("chart"), ins("chart"), ins("table", "check")])).toBe("2 charts and 1 table, 1 with notes");
  expect(boardSummary([ins("metrics")])).toBe("1 set of figures");
  expect(boardSummary([ins("chart"), ins("table"), ins("metrics")])).toBe("1 chart, 1 table and 1 set of figures");
});

test("the span runs from the oldest pin to the newest", () => {
  const s = boardSpan([ins("chart", null, "2026-12-03T00:00:00Z"), ins("chart", null, "2026-11-20T00:00:00Z")]);
  expect(s?.first.toISOString()).toBe("2026-11-20T00:00:00.000Z");
  expect(s?.last.toISOString()).toBe("2026-12-03T00:00:00.000Z");
});
