// The combine sheet's draft recipe and the pure reducer that edits it. Shared by the guided sheet and the data map.
import type {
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
  | { type: "applySuggestion"; suggestion: Suggestion; hint?: SummarizeHint | null }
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

/** Group the side by its bucketed key, keeping any groups and measures already there. */
function withBucketGroup(s: Summarize | null, key: GroupKey): Summarize {
  const cur = s ?? { by: [], measures: [] };
  return cur.by.some((k) => sameKey(k, key)) ? cur : { ...cur, by: [...cur.by, key] };
}

function applySuggestion(d: RecipeDraft, sg: Suggestion, hint?: SummarizeHint | null): RecipeDraft {
  if (d.recipe.kind === "stack") return d; // a stack has no key pairs
  const lb = sg.left_bucket ?? null;
  const rb = sg.right_bucket ?? null;
  const keys: KeyPair[] = [{ left: lb ? `${sg.left}_${lb}` : sg.left, right: rb ? `${sg.right}_${rb}` : sg.right }];
  const sums: (Summarize | null)[] = d.recipe.inputs.map((inp) => inp.summarize);
  if (hint) {
    const i = hint.side === "left" ? 0 : 1;
    sums[i] = { by: hint.by.map((k) => ({ ...k })), measures: hint.measures.map((m) => ({ ...m })) };
  }
  if (lb) sums[0] = withBucketGroup(sums[0], { column: sg.left, bucket: lb });
  if (rb) sums[1] = withBucketGroup(sums[1], { column: sg.right, bucket: rb });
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
      return applySuggestion(state, action.suggestion, action.hint);
    case "load":
      return { id: action.dataset.id, recipe: action.dataset.recipe, dirty: false };
  }
}

/** "orders + targets" for a join (or two tables); "orders, targets and 2 more" for a longer stack. */
export function defaultName(recipe: Recipe, tableNames: string[]): string {
  const names = tableNames.filter(Boolean).slice(0, recipe.inputs.length);
  const name = names.length <= 2 ? names.join(" + ") : `${names[0]}, ${names[1]} and ${names.length - 2} more`;
  return name.slice(0, MAX_NAME);
}

const refChosen = (ref: Ref) => ("dataset" in ref ? !!ref.dataset : !!ref.source && !!ref.table);

/** True when the recipe is complete enough to preview or save: tables chosen, a join's keys filled, a name. */
export function isPreviewable(recipe: Recipe): boolean {
  if (!recipe.name.trim() || recipe.inputs.length < 2 || !recipe.inputs.every((i) => refChosen(i.ref))) return false;
  if (recipe.kind === "stack") return true;
  return recipe.inputs.length === 2 && recipe.keys.some((k) => k.left && k.right) && recipe.keys.every((k) => k.left && k.right);
}
