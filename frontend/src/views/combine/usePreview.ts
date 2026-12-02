import { keepPreviousData, useQuery } from "@tanstack/react-query";
import { useEffect, useState } from "react";
import { api, ApiError } from "../../api/client";
import type { PreviewOut, Recipe } from "../../api/types";
import { isPreviewable } from "./recipe";

export const PREVIEW_DEBOUNCE_MS = 400;

type Slow = { name: string; inputs: Pick<Recipe["inputs"][number], "filter" | "summarize">[] };

// Typing edits: filters, summaries and the name (the name doesn't change rows, so it shouldn't cost a request per key)
const slowOf = (r: Recipe): string =>
  JSON.stringify({ name: r.name, inputs: r.inputs.map(({ filter, summarize }) => ({ filter, summarize })) });
const fastOf = (r: Recipe): string => {
  const { name: _name, ...rest } = r;
  return JSON.stringify({ ...rest, inputs: r.inputs.map(({ ref }) => ref) });
};

/** The recipe with its filters, summaries and name swapped for the settled ones. */
function withSlow(r: Recipe, slow: string): Recipe {
  const parts = JSON.parse(slow) as Slow;
  return {
    ...r,
    name: parts.name,
    inputs: r.inputs.map((inp, i) => ({ ...inp, ...(parts.inputs[i] ?? { filter: [], summarize: null }) })),
  };
}

export type PreviewState = { data?: PreviewOut; errors?: string[]; loading: boolean };

/**
 * Live preview of a recipe. Filter, summary and name edits wait 400 ms for typing to settle; anything else (tables, keys,
 * keep) previews at once and takes any pending edit with it. ``id`` is the dataset being edited.
 */
export function usePreview(wid: string, recipe: Recipe, opts: { enabled: boolean; id?: string }): PreviewState {
  const slow = slowOf(recipe);
  const fast = fastOf(recipe);
  const [settled, setSettled] = useState(slow);
  const [seenFast, setSeenFast] = useState(fast);
  let slowNow = settled;
  if (fast !== seenFast) {
    // derived state: apply during render so no query is made with the stale edit
    setSeenFast(fast);
    setSettled(slow);
    slowNow = slow;
  }

  useEffect(() => {
    if (slow === slowNow) return;
    const t = setTimeout(() => setSettled(slow), PREVIEW_DEBOUNCE_MS);
    return () => clearTimeout(t);
  }, [slow, slowNow]);

  const effective = withSlow(recipe, slowNow);
  const active = opts.enabled && isPreviewable(effective);
  const query = useQuery({
    queryKey: ["combine-preview", wid, JSON.stringify({ id: opts.id ?? null, recipe: effective })],
    queryFn: () => api.previewDataset(wid, effective, opts.id),
    enabled: active,
    retry: false,
    placeholderData: keepPreviousData,
  });

  const error = query.error;
  const errors = error ? (error instanceof ApiError && error.errors?.length ? error.errors : [error.message]) : undefined;
  return {
    data: error ? undefined : query.data,
    errors,
    loading: active && (query.isFetching || slow !== slowNow),
  };
}
