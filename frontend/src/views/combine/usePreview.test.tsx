import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, renderHook } from "@testing-library/react";
import type { ReactNode } from "react";
import { afterEach, beforeEach, expect, test, vi } from "vitest";
import { ApiError } from "../../api/client";
import type { PreviewOut, Recipe } from "../../api/types";

const previewDataset = vi.hoisted(() => vi.fn());
vi.mock("../../api/client", async (orig) => ({
  ...(await orig<typeof import("../../api/client")>()),
  api: { previewDataset },
}));
import { usePreview } from "./usePreview";

const out: PreviewOut = { columns: ["a"], rows: [[1]], row_count: 1, match: null, warnings: [], estimated_rows: 1 };
const recipe = (over: Partial<Recipe> = {}, filter: Recipe["inputs"][0]["filter"] = []): Recipe => ({
  name: "x",
  kind: "join",
  inputs: [
    { ref: { source: "db", table: "orders" }, filter, summarize: null },
    { ref: { source: "files", table: "targets" }, filter: [], summarize: null },
  ],
  keys: [{ left: "a", right: "b" }],
  keep: "left",
  normalize: false,
  ...over,
});
const cond = (v: number) => [{ column: "a", op: "=" as const, value: v }];

function setup(initial: Recipe, opts: { enabled?: boolean; id?: string } = {}) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false, gcTime: Infinity } } });
  const wrapper = ({ children }: { children: ReactNode }) => <QueryClientProvider client={qc}>{children}</QueryClientProvider>;
  return renderHook(({ r }) => usePreview("w1", r, { enabled: opts.enabled ?? true, id: opts.id }), {
    wrapper,
    initialProps: { r: initial },
  });
}
const flush = (ms: number) => act(async () => void (await vi.advanceTimersByTimeAsync(ms)));

beforeEach(() => {
  vi.useFakeTimers();
  previewDataset.mockReset();
  previewDataset.mockResolvedValue(out);
});
afterEach(() => vi.useRealTimers());

test("preview debounces filter edits but not keep", async () => {
  const h = setup(recipe());
  await flush(0);
  expect(previewDataset).toHaveBeenCalledTimes(1);
  expect(h.result.current.data).toEqual(out);

  h.rerender({ r: recipe({}, cond(1)) });
  await flush(100);
  h.rerender({ r: recipe({}, cond(2)) });
  await flush(100);
  h.rerender({ r: recipe({}, cond(3)) });
  await flush(300);
  expect(previewDataset).toHaveBeenCalledTimes(1);
  expect(h.result.current.loading).toBe(true); // still waiting out the debounce
  await flush(200);
  expect(previewDataset).toHaveBeenCalledTimes(2);
  expect(previewDataset.mock.calls[1][1].inputs[0].filter).toEqual(cond(3));

  h.rerender({ r: recipe({ keep: "all" }, cond(3)) });
  await flush(0);
  expect(previewDataset).toHaveBeenCalledTimes(3);
  expect(previewDataset.mock.calls[2][1].keep).toBe("all");
});

test("an immediate change flushes a pending filter edit instead of using the stale one", async () => {
  const h = setup(recipe());
  await flush(0);
  h.rerender({ r: recipe({}, cond(7)) });
  await flush(100);
  h.rerender({ r: recipe({ normalize: true }, cond(7)) });
  await flush(0);
  expect(previewDataset).toHaveBeenCalledTimes(2);
  expect(previewDataset.mock.calls[1][1]).toMatchObject({ normalize: true });
  expect(previewDataset.mock.calls[1][1].inputs[0].filter).toEqual(cond(7));
  await flush(500);
  expect(previewDataset).toHaveBeenCalledTimes(2);
});

test("name edits are debounced like filters", async () => {
  const h = setup(recipe());
  await flush(0);
  h.rerender({ r: recipe({ name: "a" }) });
  await flush(100);
  h.rerender({ r: recipe({ name: "ab" }) });
  await flush(300);
  expect(previewDataset).toHaveBeenCalledTimes(1);
  await flush(200);
  expect(previewDataset).toHaveBeenCalledTimes(2);
  expect(previewDataset.mock.calls[1][1].name).toBe("ab");
});

test("never fires an incomplete recipe even when enabled", async () => {
  setup(recipe({ keys: [] }));
  await flush(1000);
  expect(previewDataset).not.toHaveBeenCalled();
});

test("passes the editing id, and does nothing while disabled", async () => {
  setup(recipe(), { enabled: false });
  await flush(1000);
  expect(previewDataset).not.toHaveBeenCalled();
  setup(recipe(), { id: "d1" });
  await flush(0);
  expect(previewDataset).toHaveBeenCalledWith("w1", expect.anything(), "d1");
});

test("422 messages come back as errors, other failures as one message", async () => {
  previewDataset.mockRejectedValueOnce(new ApiError(422, "a; b", { errors: ["Join key nope not found in orders.", "b"] }));
  const h = setup(recipe());
  await flush(0);
  expect(h.result.current.errors).toEqual(["Join key nope not found in orders.", "b"]);
  expect(h.result.current.data).toBeUndefined();
  expect(h.result.current.loading).toBe(false);

  previewDataset.mockRejectedValueOnce(new ApiError(409, "Couldn't combine these tables: boom"));
  const h2 = setup(recipe({ name: "other" }));
  await flush(0);
  expect(h2.result.current.errors).toEqual(["Couldn't combine these tables: boom"]);
});
