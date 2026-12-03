// The combine sheet's draft recipe and the pure reducer that edits it. Shared by the guided sheet and the data map.
import type {
  ColType,
  Condition,
  DatasetOut,
  GroupKey,
  KeyPair,
  Recipe,
  RecipeInput,
  Ref,
  Suggestion,
  Summarize,
  SummarizeHint,
} from "../../api/types";
import { describeCondition, describeSummary } from "./describe";

export type RecipeDraft = { id?: string; recipe: Recipe; dirty: boolean };

export type RecipeAction =
  | { type: "setKind"; kind: Recipe["kind"] }
  | { type: "setInput"; i: number; ref: Ref }
  | { type: "addInput"; ref?: Ref }
  | { type: "removeInput"; i: number }
  | { type: "setKeys"; pairs: KeyPair[] }
  | { type: "addKey" }
  | { type: "removeKey"; i: number }
  | { type: "setKeep"; keep: Recipe["keep"] }
  | { type: "setNormalize"; normalize: boolean }
  | { type: "setFilter"; i: number; conditions: Condition[] }
  | { type: "setSummarize"; i: number; summarize: Summarize | null }
  | { type: "setName"; name: string }
  /** `suggestions` is the server's ranked list: with a hint, each group it summarizes by gets its pair too. */
  | { type: "applySuggestion"; suggestion: Suggestion; hint?: SummarizeHint | null; suggestions?: Suggestion[] }
  | { type: "load"; dataset: DatasetOut };

export const MAX_INPUTS = 8;
const MAX_NAME = 80;

const emptyRef: Ref = { source: "", table: "" };
const blankInput = (ref: Ref): RecipeInput => ({ ref, filter: [], summarize: null });
const sameRef = (a: Ref, b: Ref) => JSON.stringify(a) === JSON.stringify(b);
const sameKey = (a: GroupKey, b: GroupKey) => a.column === b.column && (a.bucket ?? null) === (b.bucket ?? null);

export function emptyDraft(): RecipeDraft {
  return {
    recipe: {
      name: "",
      kind: "join",
      inputs: [blankInput(emptyRef), blankInput(emptyRef)],
      keys: [],
      keep: "left",
      normalize: false,
    },
    dirty: false,
  };
}

const edit = (d: RecipeDraft, patch: Partial<Recipe>): RecipeDraft => ({ ...d, recipe: { ...d.recipe, ...patch }, dirty: true });

const editInput = (d: RecipeDraft, i: number, fn: (inp: RecipeInput) => RecipeInput): RecipeDraft =>
  i < 0 || i >= d.recipe.inputs.length
    ? d
    : edit(d, { inputs: d.recipe.inputs.map((inp, n) => (n === i ? fn(inp) : inp)) });

/** Group the side by a key as well, keeping any groups and measures already there. */
function withGroup(s: Summarize | null, key: GroupKey): Summarize {
  const cur = s ?? { by: [], measures: [] };
  return cur.by.some((k) => sameKey(k, key)) ? cur : { ...cur, by: [...cur.by, key] };
}

/** One side of a suggested pair as a group key: the column, and its date bucket when it has one. */
const sideOf = (sg: Suggestion, side: 0 | 1): GroupKey =>
  side === 0 ? { column: sg.left, bucket: sg.left_bucket ?? null } : { column: sg.right, bucket: sg.right_bucket ?? null };
/** A group key's column after summarizing: a bucketed date reads "order_date_month". */
const keyColumn = (k: GroupKey) => (k.bucket ? `${k.column}_${k.bucket}` : k.column);

/**
 * The pairs to match on: the chosen one first, then, when a side is summarized first, a pair for each other group
 * of that summary (the best-ranked suggestion whose columns are still free). Matching on fewer columns than the
 * summary groups by would pair each row with every group that shares the key: the fan-out the summary is there
 * to prevent.
 */
function pairsFor(chosen: Suggestion, ranked: Suggestion[], hint?: SummarizeHint | null): Suggestion[] {
  const pairs = [chosen];
  if (!hint) return pairs;
  const side = hint.side === "left" ? 0 : 1;
  for (const group of hint.by) {
    if (pairs.some((p) => sameKey(sideOf(p, side), group))) continue;
    const next = ranked.find((s) => sameKey(sideOf(s, side), group) && !pairs.some((p) => p.left === s.left || p.right === s.right));
    if (next) pairs.push(next);
  }
  return pairs;
}

function applySuggestion(d: RecipeDraft, sg: Suggestion, hint?: SummarizeHint | null, ranked: Suggestion[] = []): RecipeDraft {
  if (d.recipe.kind === "stack") return d; // a stack has no key pairs
  const pairs = pairsFor(sg, ranked, hint);
  const keys: KeyPair[] = pairs.map((p) => ({ left: keyColumn(sideOf(p, 0)), right: keyColumn(sideOf(p, 1)) }));
  const sums: (Summarize | null)[] = d.recipe.inputs.map((inp) => inp.summarize);
  if (hint) {
    const i = hint.side === "left" ? 0 : 1;
    sums[i] = { by: hint.by.map((k) => ({ ...k })), measures: hint.measures.map((m) => ({ ...m })) };
  }
  // A bucketed date key needs its side grouped by the bucket; a summarized side keeps every key it matches on.
  for (const side of [0, 1] as const) {
    if (sums[side] || pairs.some((p) => sideOf(p, side).bucket)) {
      for (const p of pairs) sums[side] = withGroup(sums[side], sideOf(p, side));
    }
  }
  return edit(d, { keys, inputs: d.recipe.inputs.map((inp, n) => ({ ...inp, summarize: sums[n] })) });
}

export function recipeReducer(state: RecipeDraft, action: RecipeAction): RecipeDraft {
  const r = state.recipe;
  switch (action.type) {
    case "setKind":
      if (action.kind === r.kind) return state;
      return action.kind === "stack"
        ? edit(state, { kind: "stack", keys: [] })
        : edit(state, { kind: "join", inputs: r.inputs.slice(0, 2) });
    case "setInput":
      // a different table has different columns: its filters, summary and its side of every key no longer apply
      if (action.i < 0 || action.i >= r.inputs.length || sameRef(r.inputs[action.i].ref, action.ref)) return state;
      return edit(state, {
        inputs: r.inputs.map((inp, n) => (n === action.i ? blankInput(action.ref) : inp)),
        keys: r.keys
          .map((k) => (action.i === 0 ? { ...k, left: "" } : action.i === 1 ? { ...k, right: "" } : k))
          .filter((k) => k.left || k.right),
      });
    case "addInput":
      return r.kind === "join" || r.inputs.length >= MAX_INPUTS ? state : edit(state, { inputs: [...r.inputs, blankInput(action.ref ?? emptyRef)] });
    case "removeInput":
      return r.inputs.length <= 2 || action.i < 0 || action.i >= r.inputs.length
        ? state
        : edit(state, { inputs: r.inputs.filter((_, n) => n !== action.i) });
    case "setKeys":
      return r.kind === "stack" ? state : edit(state, { keys: action.pairs });
    case "addKey":
      return r.kind === "stack" ? state : edit(state, { keys: [...r.keys, { left: "", right: "" }] });
    case "removeKey":
      return edit(state, { keys: r.keys.filter((_, n) => n !== action.i) });
    case "setKeep":
      return edit(state, { keep: action.keep });
    case "setNormalize":
      return edit(state, { normalize: action.normalize });
    case "setFilter":
      return editInput(state, action.i, (inp) => ({ ...inp, filter: action.conditions }));
    case "setSummarize":
      return editInput(state, action.i, (inp) => ({ ...inp, summarize: action.summarize }));
    case "setName":
      return edit(state, { name: action.name });
    case "applySuggestion":
      return applySuggestion(state, action.suggestion, action.hint, action.suggestions);
    case "load":
      return { id: action.dataset.id, recipe: action.dataset.recipe, dirty: false };
  }
}

/** A name the way the server keys it (its slug): "Orders + Targets" and "orders_targets" are the same name. */
export const nameKey = (name: string) =>
  name
    .normalize("NFKD")
    .replace(/[\u0080-\uffff]/g, "")
    .trim()
    .replace(/([a-z0-9])([A-Z])/g, "$1_$2")
    .replace(/[^0-9a-zA-Z]+/g, "_")
    .replace(/^_+|_+$/g, "")
    .toLowerCase();

/**
 * "orders + targets" for a join (or two tables); "orders, targets and 2 more" for a longer stack. When a dataset
 * already has that name (`taken`), a number follows: "orders + targets 2".
 */
export function defaultName(recipe: Recipe, tableNames: string[], taken: readonly string[] = []): string {
  const names = tableNames.filter(Boolean).slice(0, recipe.inputs.length);
  const name = (names.length <= 2 ? names.join(" + ") : `${names[0]}, ${names[1]} and ${names.length - 2} more`).slice(0, MAX_NAME);
  const used = new Set(taken.map(nameKey));
  if (!name || !used.has(nameKey(name))) return name;
  for (let n = 2; ; n++) {
    const suffix = ` ${n}`;
    const next = `${name.slice(0, MAX_NAME - suffix.length).trimEnd()}${suffix}`;
    if (!used.has(nameKey(next))) return next;
  }
}

const refChosen = (ref: Ref) => ("dataset" in ref ? !!ref.dataset : !!ref.source && !!ref.table);

/** True when the recipe is complete enough to preview or save: tables chosen, a join's keys filled, a name. */
export function isPreviewable(recipe: Recipe): boolean {
  if (!recipe.name.trim() || recipe.inputs.length < 2 || !recipe.inputs.every((i) => refChosen(i.ref))) return false;
  if (recipe.kind === "stack") return true;
  return recipe.inputs.length === 2 && recipe.keys.some((k) => k.left && k.right) && recipe.keys.every((k) => k.left && k.right);
}

// A filter value's type, read from the value itself (the summary has no schema): ISO dates read as dates.
const typeOfValue = (c: Condition): ColType => {
  const v = Array.isArray(c.value) ? c.value[0] : c.value;
  if (typeof v === "number") return "number";
  return typeof v === "string" && /^\d{4}-\d{2}-\d{2}/.test(v) ? "date" : "text";
};

function describeInput(input: RecipeInput, label: string): string {
  const where = input.filter.length ? `${label} where ${input.filter.map((c) => describeCondition(c, typeOfValue(c))).join(" and ")}` : label;
  return input.summarize ? describeSummary(input.filter.length ? `${where},` : where, input.summarize) : where;
}

/** A key as people read it: a bucketed date key ("order_date_month") by its grain ("month"). */
function keyWord(input: RecipeInput | undefined, column: string): string {
  return input?.summarize?.by.find((k) => k.bucket && `${k.column}_${k.bucket}` === column)?.bucket ?? column;
}

function and(items: string[]): string {
  return items.length <= 1 ? items.join("") : `${items.slice(0, -1).join(", ")} and ${items[items.length - 1]}`;
}

/**
 * One line saying what a saved dataset does, for the sidebar, the inspector and the map:
 * "orders summed per month and region, joined to targets on month and region".
 */
export function recipeSummary(dataset: DatasetOut, tableLabel: (ref: Ref) => string): string {
  const { inputs, keys, kind } = dataset.recipe;
  const parts = inputs.map((inp) => describeInput(inp, tableLabel(inp.ref)));
  if (kind === "stack") return `${parts[0]} stacked with ${and(parts.slice(1))}`;
  const on = keys.map((k) => {
    const l = keyWord(inputs[0], k.left);
    const r = keyWord(inputs[1], k.right);
    return l === r ? l : `${l} = ${r}`;
  });
  return on.length ? `${parts[0]}, joined to ${parts[1]} on ${and(on)}` : `${parts[0]}, joined to ${parts[1]}`;
}

/** Name a recipe's inputs: a table by its name, a combined dataset by its own name. */
export const refLabel =
  (datasets: readonly DatasetOut[]) =>
  (ref: Ref): string =>
    "dataset" in ref ? (datasets.find((d) => d.id === ref.dataset)?.name ?? "a combined dataset") : ref.table;
