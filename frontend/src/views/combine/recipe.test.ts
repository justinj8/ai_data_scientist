import { describe, expect, test } from "vitest";
import type { DatasetOut, Recipe, Ref, Suggestion, SummarizeHint } from "../../api/types";
import { defaultName, isPreviewable, recipeReducer, recipeSummary, type RecipeDraft } from "./recipe";

const t = (source: string, table: string): Ref => ({ source, table });
const input = (ref: Ref) => ({ ref, filter: [], summarize: null });
const join = (a: Ref, b: Ref): Recipe => ({
  name: "x",
  kind: "join",
  inputs: [input(a), input(b)],
  keys: [],
  keep: "left",
  normalize: false,
});
const draft = (recipe: Recipe, extra: Partial<RecipeDraft> = {}): RecipeDraft => ({ recipe, dirty: false, ...extra });
const orders = t("db", "orders");
const targets = t("files", "targets");
const base = () => draft(join(orders, targets));

const hint: SummarizeHint = {
  side: "left",
  by: [{ column: "order_date", bucket: "month" }, { column: "region" }],
  measures: [{ column: "revenue", agg: "sum" }],
  reason: "",
};

describe("recipeReducer", () => {
  test("applySuggestion with a summarize hint remaps the left key", () => {
    const suggestion: Suggestion = { left: "order_date", right: "month", left_bucket: "month", score: 0.9, overlap: 0.96, reason: "" };
    const s = recipeReducer(base(), { type: "applySuggestion", suggestion, hint });
    expect(s.recipe.keys).toEqual([{ left: "order_date_month", right: "month" }]);
    expect(s.recipe.inputs[0].summarize?.measures).toEqual([{ column: "revenue", agg: "sum" }]);
    expect(s.recipe.inputs[0].summarize?.by).toEqual(hint.by);
    expect(s.recipe.inputs[1].summarize).toBeNull();
    expect(s.dirty).toBe(true);
  });

  test("a right_bucket remaps the right key and summarizes the right side", () => {
    const suggestion: Suggestion = { left: "month", right: "order_date", right_bucket: "month", score: 0.9, overlap: 1, reason: "" };
    const rightHint: SummarizeHint = { ...hint, side: "right" };
    const s = recipeReducer(base(), { type: "applySuggestion", suggestion, hint: rightHint });
    expect(s.recipe.keys).toEqual([{ left: "month", right: "order_date_month" }]);
    expect(s.recipe.inputs[1].summarize?.by).toContainEqual({ column: "order_date", bucket: "month" });
    expect(s.recipe.inputs[0].summarize).toBeNull();
  });

  test("a bucketed suggestion without a hint still groups its side by the bucket", () => {
    const suggestion: Suggestion = { left: "order_date", right: "month", left_bucket: "month", score: 0.9, overlap: 1, reason: "" };
    const s = recipeReducer(base(), { type: "applySuggestion", suggestion });
    expect(s.recipe.keys).toEqual([{ left: "order_date_month", right: "month" }]);
    expect(s.recipe.inputs[0].summarize).toEqual({ by: [{ column: "order_date", bucket: "month" }], measures: [] });
  });

  test("a hint that lacks the bucketed key gets it added", () => {
    const suggestion: Suggestion = { left: "order_date", right: "month", left_bucket: "month", score: 0.9, overlap: 1, reason: "" };
    const s = recipeReducer(base(), {
      type: "applySuggestion",
      suggestion,
      hint: { ...hint, by: [{ column: "region" }] },
    });
    expect(s.recipe.inputs[0].summarize?.by).toEqual([{ column: "region" }, { column: "order_date", bucket: "month" }]);
  });

  test("a plain suggestion only sets keys; a hint alone summarizes its side", () => {
    const suggestion: Suggestion = { left: "customer_id", right: "customer_id", score: 0.9, overlap: 1, reason: "" };
    const plain = recipeReducer(base(), { type: "applySuggestion", suggestion });
    expect(plain.recipe.keys).toEqual([{ left: "customer_id", right: "customer_id" }]);
    expect(plain.recipe.inputs[0].summarize).toBeNull();
    const withHint = recipeReducer(base(), { type: "applySuggestion", suggestion, hint });
    expect(withHint.recipe.inputs[0].summarize?.measures).toHaveLength(1);
    expect(withHint.recipe.keys).toEqual([{ left: "customer_id", right: "customer_id" }]);
  });

  // The server's answer for orders (Postgres) x retail_workbook__targets: two pairs and a summary per region + month.
  const REGION: Suggestion = { left: "region", right: "region", score: 0.86, overlap: 1, reason: "" };
  const MONTH: Suggestion = { left: "order_date", right: "month", left_bucket: "month", right_bucket: null, score: 0.78, overlap: 1, reason: "" };
  const SERVER_HINT: SummarizeHint = {
    side: "left",
    by: [
      { column: "region", bucket: null },
      { column: "order_date", bucket: "month" },
    ],
    measures: [
      { column: "revenue", agg: "sum" },
      { column: "units", agg: "sum" },
    ],
    reason: "",
  };

  test("a suggestion with a hint keys on every summarized group (the top pair first)", () => {
    const s = recipeReducer(base(), { type: "applySuggestion", suggestion: REGION, hint: SERVER_HINT, suggestions: [REGION, MONTH] });
    expect(s.recipe.keys).toEqual([
      { left: "region", right: "region" },
      { left: "order_date_month", right: "month" },
    ]);
    expect(s.recipe.inputs[0].summarize).toEqual({ by: SERVER_HINT.by, measures: SERVER_HINT.measures });
    expect(s.recipe.inputs[1].summarize).toBeNull();
  });

  test("the dragged pair goes first, the hint's other group follows", () => {
    const s = recipeReducer(base(), { type: "applySuggestion", suggestion: MONTH, hint: SERVER_HINT, suggestions: [REGION, MONTH] });
    expect(s.recipe.keys).toEqual([
      { left: "order_date_month", right: "month" },
      { left: "region", right: "region" },
    ]);
    expect(s.recipe.inputs[0].summarize?.by).toEqual(SERVER_HINT.by);
  });

  test("other suggestions outside the hint's groups, or reusing a column, are not added", () => {
    const other: Suggestion = { left: "order_id", right: "month", score: 0.3, overlap: 0.1, reason: "" };
    const again: Suggestion = { left: "region", right: "target", score: 0.2, overlap: 0.1, reason: "" };
    // ranked best first, as the server sends them: one pair per group, never a column twice
    const s = recipeReducer(base(), {
      type: "applySuggestion",
      suggestion: MONTH,
      hint: SERVER_HINT,
      suggestions: [REGION, MONTH, again, other],
    });
    expect(s.recipe.keys).toEqual([
      { left: "order_date_month", right: "month" },
      { left: "region", right: "region" },
    ]);
    const noHint = recipeReducer(base(), { type: "applySuggestion", suggestion: MONTH, suggestions: [REGION, MONTH] });
    expect(noHint.recipe.keys).toEqual([{ left: "order_date_month", right: "month" }]);
  });

  test("a hint that doesn't group by the chosen pair keeps that pair's column in the summary", () => {
    const id: Suggestion = { left: "customer_id", right: "customer_id", score: 0.9, overlap: 1, reason: "" };
    const s = recipeReducer(base(), { type: "applySuggestion", suggestion: id, hint: SERVER_HINT, suggestions: [REGION, MONTH, id] });
    expect(s.recipe.keys[0]).toEqual({ left: "customer_id", right: "customer_id" });
    // every key must survive the summary, or the join can't find it
    for (const k of s.recipe.keys) {
      const by = s.recipe.inputs[0].summarize!.by.map((g) => (g.bucket ? `${g.column}_${g.bucket}` : g.column));
      expect(by).toContain(k.left);
    }
  });

  test("setKind stack clears keys; join keeps two inputs", () => {
    const withKeys = draft({ ...join(orders, targets), keys: [{ left: "a", right: "b" }] });
    const stack = recipeReducer(withKeys, { type: "setKind", kind: "stack" });
    expect(stack.recipe.kind).toBe("stack");
    expect(stack.recipe.keys).toEqual([]);
    const three = recipeReducer(stack, { type: "addInput", ref: t("db", "refunds") });
    expect(three.recipe.inputs).toHaveLength(3);
    const back = recipeReducer(three, { type: "setKind", kind: "join" });
    expect(back.recipe.kind).toBe("join");
    expect(back.recipe.inputs).toHaveLength(2);
  });

  test("inputs: set resets filters, add stops at eight, remove stops at two", () => {
    let s = recipeReducer(base(), { type: "setFilter", i: 0, conditions: [{ column: "a", op: "=", value: 1 }] });
    s = recipeReducer(s, { type: "setInput", i: 0, ref: t("db", "returns") });
    expect(s.recipe.inputs[0]).toEqual(input(t("db", "returns")));
    const same = recipeReducer(
      recipeReducer(base(), { type: "setFilter", i: 0, conditions: [{ column: "a", op: "=", value: 1 }] }),
      { type: "setInput", i: 0, ref: orders },
    );
    expect(same.recipe.inputs[0].filter).toHaveLength(1);
    let st = recipeReducer(base(), { type: "setKind", kind: "stack" });
    for (let n = 0; n < 10; n++) st = recipeReducer(st, { type: "addInput", ref: t("db", `t${n}`) });
    expect(st.recipe.inputs).toHaveLength(8);
    const two = recipeReducer(base(), { type: "removeInput", i: 0 });
    expect(two.recipe.inputs).toHaveLength(2);
    expect(recipeReducer(st, { type: "removeInput", i: 7 }).recipe.inputs).toHaveLength(7);
  });

  test("shape invariants: a stack takes no keys, a join takes no third input", () => {
    const stack = recipeReducer(base(), { type: "setKind", kind: "stack" });
    const suggestion: Suggestion = { left: "a", right: "b", score: 1, overlap: 1, reason: "" };
    expect(recipeReducer(stack, { type: "addKey" }).recipe.keys).toEqual([]);
    expect(recipeReducer(stack, { type: "setKeys", pairs: [{ left: "a", right: "b" }] }).recipe.keys).toEqual([]);
    expect(recipeReducer(stack, { type: "applySuggestion", suggestion }).recipe.keys).toEqual([]);
    expect(recipeReducer(base(), { type: "addInput", ref: t("db", "x") }).recipe.inputs).toHaveLength(2);
  });

  test("setInput clears only the changed side of each key and drops emptied pairs", () => {
    const d = draft({ ...join(orders, targets), keys: [{ left: "a", right: "b" }, { left: "c", right: "" }] });
    const right = recipeReducer(d, { type: "setInput", i: 1, ref: t("files", "other") });
    expect(right.recipe.keys).toEqual([{ left: "a", right: "" }, { left: "c", right: "" }]);
    const left = recipeReducer(d, { type: "setInput", i: 0, ref: t("db", "other") });
    expect(left.recipe.keys).toEqual([{ left: "", right: "b" }]);
  });

  test("keys, keep, normalize, filter, summarize and name edit the recipe and mark it dirty", () => {
    let s = recipeReducer(base(), { type: "addKey" });
    expect(s.recipe.keys).toEqual([{ left: "", right: "" }]);
    s = recipeReducer(s, { type: "setKeys", pairs: [{ left: "a", right: "b" }, { left: "c", right: "d" }] });
    s = recipeReducer(s, { type: "removeKey", i: 0 });
    expect(s.recipe.keys).toEqual([{ left: "c", right: "d" }]);
    s = recipeReducer(s, { type: "setKeep", keep: "all" });
    s = recipeReducer(s, { type: "setNormalize", normalize: true });
    s = recipeReducer(s, { type: "setName", name: "Sales" });
    s = recipeReducer(s, { type: "setSummarize", i: 1, summarize: { by: [{ column: "month" }], measures: [] } });
    expect(s.recipe).toMatchObject({ keep: "all", normalize: true, name: "Sales" });
    expect(s.recipe.inputs[1].summarize?.by).toEqual([{ column: "month" }]);
    s = recipeReducer(s, { type: "setSummarize", i: 1, summarize: null });
    expect(s.recipe.inputs[1].summarize).toBeNull();
    expect(s.dirty).toBe(true);
  });

  test("load sets id and a clean draft", () => {
    const dataset = { id: "d1", name: "x", slug: "x", recipe: join(orders, targets), status: "ok", rows: 3, snapshots: [], updated_at: "" } as DatasetOut;
    const s = recipeReducer({ ...base(), dirty: true }, { type: "load", dataset });
    expect(s).toEqual({ id: "d1", recipe: dataset.recipe, dirty: false });
  });

  test("the reducer never sends fields the server forbids", () => {
    const s = recipeReducer(base(), { type: "setName", name: "n" });
    expect(Object.keys(s.recipe).sort()).toEqual(["inputs", "keep", "keys", "kind", "name", "normalize"]);
    expect(Object.keys(s.recipe.inputs[0]).sort()).toEqual(["filter", "ref", "summarize"]);
  });
});

describe("isPreviewable", () => {
  const ok = (): Recipe => ({ ...join(orders, targets), keys: [{ left: "a", right: "b" }] });
  test("needs tables, a filled key for a join, and a name", () => {
    expect(isPreviewable(ok())).toBe(true);
    expect(isPreviewable({ ...ok(), name: "  " })).toBe(false);
    expect(isPreviewable({ ...ok(), keys: [] })).toBe(false);
    expect(isPreviewable({ ...ok(), keys: [{ left: "a", right: "" }] })).toBe(false);
    expect(isPreviewable({ ...ok(), inputs: [input(orders), input(t("", ""))] })).toBe(false);
    expect(isPreviewable({ ...ok(), inputs: [input(orders), input({ dataset: "" })] })).toBe(false);
    expect(isPreviewable({ ...ok(), inputs: [input(orders), input({ dataset: "d1" })] })).toBe(true);
  });
  test("a stack needs no keys", () => {
    expect(isPreviewable({ ...ok(), kind: "stack", keys: [] })).toBe(true);
  });
});

describe("defaultName", () => {
  test("join and stack", () => {
    expect(defaultName(join(orders, targets), ["orders", "targets"])).toBe("orders + targets");
    const stack = { ...join(orders, targets), kind: "stack" as const, inputs: [orders, targets, orders, targets].map(input) };
    expect(defaultName(stack, ["orders", "targets", "a", "b"])).toBe("orders, targets and 2 more");
    expect(defaultName(stack, ["orders", "targets"])).toBe("orders + targets");
  });
  test("steps past names already taken", () => {
    const r = join(orders, targets);
    expect(defaultName(r, ["orders", "targets"], ["orders + targets"])).toBe("orders + targets 2");
    // the server compares names by their slug: "Orders + Targets" is taken too
    expect(defaultName(r, ["orders", "targets"], ["Orders  +  Targets", "orders + targets 2"])).toBe("orders + targets 3");
    expect(defaultName(r, ["orders", "targets"], ["revenue vs target"])).toBe("orders + targets");
    const long = defaultName(r, ["a".repeat(60), "b".repeat(60)], [defaultName(r, ["a".repeat(60), "b".repeat(60)])]);
    expect(long.length).toBeLessThanOrEqual(80);
    expect(long.endsWith(" 2")).toBe(true);
  });
  test("is capped at 80 characters", () => {
    expect(defaultName(join(orders, targets), ["a".repeat(60), "b".repeat(60)]).length).toBeLessThanOrEqual(80);
  });
});

describe("recipeSummary", () => {
  const l = (ref: Ref) => ("dataset" in ref ? "q1 sales" : ref.table);
  const DS: DatasetOut = {
    id: "D1",
    name: "orders + targets",
    slug: "orders_targets",
    status: "ok",
    rows: 48,
    snapshots: [],
    updated_at: "2026-11-30T14:14:00Z",
    recipe: {
      ...join(orders, targets),
      inputs: [{ ...input(orders), summarize: { by: hint.by, measures: hint.measures } }, input(targets)],
      keys: [
        { left: "order_date_month", right: "month" },
        { left: "region", right: "region" },
      ],
    },
  };

  test("recipeSummary", () => expect(recipeSummary(DS, l)).toBe("orders summed per month and region, joined to targets on month and region"));

  test("filters, differently named keys and dataset inputs", () => {
    const recipe: Recipe = {
      ...join({ dataset: "D0" }, targets),
      inputs: [
        { ref: { dataset: "D0" }, filter: [{ column: "region", op: "=", value: "West" }], summarize: null },
        { ...input(targets), filter: [{ column: "month", op: ">=", value: "2025-01-01" }] },
      ],
      keys: [{ left: "rep_id", right: "id" }],
    };
    expect(recipeSummary({ ...DS, recipe }, l)).toBe(
      "q1 sales where region is West, joined to targets where month is on or after 2025-01-01 on rep_id = id",
    );
  });

  test("a stack lists its tables", () => {
    const recipe: Recipe = { ...join(orders, targets), kind: "stack", inputs: [input(orders), input(targets), input(t("files", "returns"))] };
    expect(recipeSummary({ ...DS, recipe }, l)).toBe("orders stacked with targets and returns");
  });
});
